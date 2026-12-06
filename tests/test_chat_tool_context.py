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

    def test_toggling_modes_preserves_prior_turns_when_no_tool_runs(self):
        previous = None
        for seq, permissions in enumerate(({}, {'allow_image':True}, {'allow_shell':True}, {}), 1):
            request, wire = self.turn(seq, **permissions)
            self.assertIn(f'Answer {seq}', wire)
            self.assertEqual(request.get('tool_choice'), 'auto')
            self.assertTrue(request['cache_prompt'])
            self.assertIn('generate_image', [tool['function']['name'] for tool in request['tools']])
            if previous:
                self.assertEqual(request['tools'], previous['tools'])
                self.assertEqual(request['messages'][:-2], previous['messages'])
            previous = request
        approvals = [message['content'].splitlines()[2] for message in request['messages'] if message['role']=='user']
        self.assertIn('no tools', approvals[0])
        self.assertIn('image generation only', approvals[1])
        self.assertIn('shell only', approvals[2])
        self.assertIn('no tools', approvals[3])
        self.image_available.assert_not_called()
        self.stop_engine.assert_not_called()
        self.start_engine.assert_not_called()
        self.generate.assert_not_called()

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
