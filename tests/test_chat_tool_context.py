import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend import chat_history, context_memory, image_generation, settings, shell_tool
import server


class ChatToolContextTests(unittest.TestCase):
    chat = 'a' * 36

    def setUp(self):
        archive = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(chat_history, 'DB', Path(archive) / 'archive.sqlite3'))
        chat_history.init()
        self.enterContext(patch.object(server, 'active_requests', 1))
        self.enterContext(patch.object(server.chat_tools, '_active_modes', {}))
        self.enterContext(patch.object(server, 'image_busy', False))
        self.enterContext(patch.object(server.voice_capture, 'session', None))
        self.enterContext(patch.object(context_memory.Engine, 'properties', create=True, return_value={}))
        self.enterContext(patch.object(context_memory.Engine, 'modalities', return_value={}))
        self.enterContext(patch.object(context_memory.Engine, 'count', return_value=250))
        self.enterContext(patch.object(context_memory.Engine, 'tokens', return_value=25))
        self.enterContext(patch.object(server.token_stats.TokenStats, 'for_engine', side_effect=lambda _:server.token_stats.TokenStats()))
        self.stop_engine = self.enterContext(patch.object(server, 'stop_engine'))
        self.start_engine = self.enterContext(patch.object(server.engine, 'start'))
        self.generate = self.enterContext(patch.object(image_generation, 'generate'))
        self.image_available = self.enterContext(patch.object(image_generation, 'available', return_value=False))
        self.shell_execute = self.enterContext(patch.object(shell_tool, 'execute'))

    def turn(self, seq, *, allow_image=False, allow_shell=False, tool_call=None):
        owner = f'{seq:036x}'
        question = f'Question {seq}'
        chat_history.mutate('begin', {'chat':self.chat, 'seq':seq, 'generation_id':owner,
                                     'text':question, 'content':question, 'files':[]})
        payload = json.dumps({'archive':{'chat':self.chat, 'seq':seq}, 'stream':True, 'generation_id':owner,
                              'image_tool':allow_image, 'shell_tool':allow_shell, 'shell_request_id':owner}).encode()
        handler = object.__new__(server.Handler)
        handler.headers = {'Content-Length':str(len(payload))}
        handler.rfile = io.BytesIO(payload)
        handler.wfile = io.BytesIO()
        handler.send_response = lambda *_: None
        handler.send_header = lambda *_: None
        handler.end_headers = lambda: None
        handler.is_desktop = lambda: True
        handler.shell_request_allowed = lambda: True

        if tool_call:
            delta = {'tool_calls':[{'index':0, 'id':'call-1', 'function':{'name':tool_call, 'arguments':'{}'}}]}
            finish = 'tool_calls'
        else:
            delta = {'content':f'Answer {seq}'}
            finish = 'stop'
        reply = {'choices':[{'delta':delta, 'finish_reason':finish}]}
        upstream = io.BytesIO(f'data: {json.dumps(reply)}\n\ndata: [DONE]\n\n'.encode())
        upstream.status = 200
        upstream.headers = {'Content-Type':'text/event-stream'}
        with patch.object(server.urllib.request, 'urlopen', return_value=upstream) as completion:
            handler.proxy_chat({**settings.DEFAULTS, 'context':8192})
        completion.assert_called_once()
        return json.loads(completion.call_args.args[0].data), handler.wfile.getvalue().decode()

    def test_toggling_modes_keeps_tool_definitions_out_of_ordinary_messages(self):
        modes=({}, {'allow_image':True}, {'allow_image':True}, {'allow_shell':True}, {}, {})
        notices={4:'@image foi desativada.', 5:'@shell foi desativada.'}
        for seq, permissions in enumerate(modes, 1):
            request, wire = self.turn(seq, **permissions)
            self.assertIn(f'Answer {seq}', wire)
            self.assertTrue(request['cache_prompt'])
            names = {tool['function']['name'] for tool in request.get('tools', [])}
            if permissions.get('allow_image'):
                self.assertEqual(names, {'generate_image'})
            elif permissions.get('allow_shell'):
                self.assertIn('run_shell', names)
                self.assertNotIn('generate_image', names)
            else:
                self.assertNotIn('tools', request)
                self.assertNotIn('tool_choice', request)
                text=f'Question {seq}'
                if seq in notices:text+='\n\n'+notices[seq]
                self.assertEqual(request['messages'][-1], {'role':'user', 'content':text})
            for notice in notices.values():
                self.assertEqual(json.dumps(request['messages']).count(notice), int(notices.get(seq)==notice))
            for previous in range(1, seq):
                self.assertIn({'role':'user', 'content':f'Question {previous}'}, request['messages'])
            self.assertNotIn('Their presence does not grant permission', json.dumps(request['messages']))
        self.image_available.assert_not_called()
        self.stop_engine.assert_not_called()
        self.start_engine.assert_not_called()
        self.generate.assert_not_called()

    def test_pencil_deactivation_is_sent_once(self):
        with patch.object(chat_history,'html_edit_job',return_value=('<!doctype html><html></html>',None,'1:legacy:0:0')):
            self.turn(1)
        request,_=self.turn(2)
        self.assertEqual(request['messages'][-1]['content'],'Question 2\n\nO lápis foi desativado.')
        request,_=self.turn(3)
        self.assertEqual(request['messages'][-1]['content'],'Question 3')
        self.assertNotIn('foi desativado',json.dumps(request['messages']))

    def test_other_turns_cannot_execute_a_tool_after_it_was_authorized(self):
        self.turn(1, allow_image=True)
        _, normal = self.turn(2, tool_call='generate_image')
        self.assertIn('No tools are authorized for this turn', normal)
        _, image = self.turn(3, allow_image=True, tool_call='run_shell')
        self.assertIn('This turn only permits the image generation tool', image)
        _, shell = self.turn(4, allow_shell=True, tool_call='generate_image')
        self.assertIn('Unexpected shell tool', shell)
        self.image_available.assert_not_called()
        self.stop_engine.assert_not_called()
        self.generate.assert_not_called()
        self.shell_execute.assert_not_called()
