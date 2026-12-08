import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image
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

    def turn(self, seq, *, allow_image=False, allow_shell=False, tool_call=None, modes=None, rounds=None, question=None):
        owner = f'{seq:036x}'
        question = question or f'Question {seq}'
        chat_history.mutate('begin', {'chat':self.chat, 'seq':seq, 'generation_id':owner,
                                     'text':question, 'content':question, 'files':[]})
        payload = json.dumps({'archive':{'chat':self.chat, 'seq':seq}, 'stream':True, 'generation_id':owner,
                              'image_tool':allow_image, 'shell_tool':allow_shell, 'shell_request_id':owner,
                              'tool_modes':modes}).encode()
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
        replies = [reply] if rounds is None else rounds
        responses = []
        for choice in replies:
            upstream = io.BytesIO(f'data: {json.dumps(choice)}\n\ndata: [DONE]\n\n'.encode())
            upstream.status = 200
            upstream.headers = {'Content-Type':'text/event-stream'}
            responses.append(upstream)
        with patch.object(server.urllib.request, 'urlopen', side_effect=responses) as completion:
            handler.proxy_chat({**settings.DEFAULTS, 'context':8192})
        self.assertEqual(completion.call_count,len(replies))
        wire=handler.wfile.getvalue().decode()
        requests=[json.loads(call.args[0].data) for call in completion.call_args_list]
        return (requests if rounds is not None else requests[0]),wire

    @staticmethod
    def native_call(name,args):
        return {'choices':[{'delta':{'tool_calls':[{'index':0,'id':name+'-1','function':{
                    'name':name,'arguments':json.dumps(args)}}]},'finish_reason':'tool_calls'}]}

    def test_web_and_pencil_share_turn_and_keep_web_result_for_followup(self):
        source='<!doctype html><html><head><title>Notebook</title></head><body></body></html>'
        version='1:legacy:0:0'
        replies=[self.native_call('web_search_exa',{'query':'python','objective':'Find the docs'}),
                 self.native_call('run_shell',{'command':'pwd','cwd':'/tmp'}),
                 self.native_call('read_code',{'version':version,'start_line':1,'end_line':1}),
                 {'choices':[{'delta':{'content':'Final answer'},'finish_reason':'stop'}]}]
        def simulated_shell(session,command,cwd,emit,save):
            emit('/tmp')
            save('/tmp',0,'complete')
            return {'output':'/tmp','exit_code':0,'status':'complete'}
        self.shell_execute.side_effect=simulated_shell
        with (patch.object(chat_history,'html_edit_job',return_value=(source,None,version)),
              patch.object(server.exa.Client,'call',return_value='Python reference https://docs.python.org') as search):
            requests,wire=self.turn(1,modes=['pencil','image','web','shell'],rounds=replies)
        self.assertEqual([tool['function']['name'] for tool in requests[0]['tools']],
                         ['web_search_exa','web_fetch_exa','generate_image',
                          *(tool['function']['name'] for tool in server.chat_tools.SHELL_TOOLS),
                          *(tool['function']['name'] for tool in server.html_edit.TOOLS)])
        self.assertEqual(search.call_count,1)
        self.assertLess(wire.index('"web_result"'),wire.index('"type": "start"'))
        self.assertLess(wire.index('"type": "end"'),wire.index('"code_read"'))
        self.assertLess(wire.index('"web_result"'),wire.index('"code_read"'))
        self.assertLess(wire.index('"code_read"'),wire.index('Final answer'))
        self.assertEqual(requests[1]['messages'][-1]['tool_call_id'],'web_search_exa-1')
        self.assertEqual(requests[2]['messages'][-1]['tool_call_id'],'run_shell-1')
        self.assertEqual(requests[3]['messages'][-1]['tool_call_id'],'read_code-1')
        followup,_=self.turn(2,modes=[])
        saved=next(message for message in followup['messages'] if message.get('tool_call_id')=='web_search_exa-1')
        self.assertIn('https://docs.python.org',saved['content'])
        self.assertTrue(followup['messages'][-1]['content'].endswith('O lápis foi desativado.'))
        self.generate.assert_not_called()
        self.shell_execute.assert_called_once()

    def test_combined_image_restores_model_and_passes_pixels_before_continuing(self):
        png=io.BytesIO()
        Image.new('RGB',(8,6),(12,34,56)).save(png,'PNG')
        self.image_available.return_value=True
        self.generate.return_value=png.getvalue()
        replies=[self.native_call('web_search_exa',{'query':'river','objective':'Find a reference'}),
                 self.native_call('generate_image',{'prompt':'A river landscape'}),
                 {'choices':[{'delta':{'reasoning_content':'Comparing the image.','content':'Here it is.'},'finish_reason':'stop'}]}]
        with (patch.object(server,'process',None),
              patch.object(server.llama_continuation,'for_chat',return_value=None),
              patch.object(context_memory.Engine,'has_vision',return_value=True),
              patch.object(server.exa.Client,'call',return_value='River reference https://example.com')):
            requests,wire=self.turn(1,modes=['web','image'],rounds=replies)
        self.assertIn('https://example.com',requests[-1]['messages'][-3]['content'])
        self.assertEqual(requests[-1]['messages'][-1]['tool_call_id'],'generate_image-1')
        self.assertEqual(requests[-1]['messages'][-1]['content'][1]['type'],'image_url')
        self.assertEqual(wire.count('"image_generated": true'),1)
        self.assertLess(wire.index('"image_generated": true'),wire.index('Comparing the image.'))
        self.assertEqual(chat_history.generated_image(self.chat,1),png.getvalue())
        self.assertIn('data: [DONE]',wire)
        self.stop_engine.assert_called_once()
        self.start_engine.assert_called_once()

    def test_typing_tool_names_does_not_select_them(self):
        request,_=self.turn(1,question='What do @image and @shell do?')
        self.assertNotIn('tools',request)
        self.assertEqual(request['messages'][-1]['content'],'What do @image and @shell do?')

    def test_three_independent_calls_return_to_the_model_together(self):
        calls=[]
        for index in range(3):
            reply=self.native_call('web_search_exa',{'query':f'source {index}','objective':'Find a reference'})
            call=reply['choices'][0]['delta']['tool_calls'][0]
            calls.append({**call,'index':index,'id':f'call-{index}'})
        replies=[{'choices':[{'delta':{'tool_calls':calls},'finish_reason':'tool_calls'}]},
                 {'choices':[{'delta':{'content':'All three checked.'},'finish_reason':'stop'}]}]
        with patch.object(server.exa.Client,'call',return_value='Reference https://example.com') as search:
            requests,wire=self.turn(1,modes=['web','image'],rounds=replies)
        self.assertNotIn('parallel_tool_calls',requests[0])
        self.assertEqual(search.call_count,3)
        self.assertEqual([m['tool_call_id'] for m in requests[1]['messages'][-3:]],['call-0','call-1','call-2'])
        self.assertLess(wire.rindex('"web_result": {'),wire.index('All three checked.'))

    def test_two_images_in_one_batch_are_archived_separately(self):
        images=[]
        for color in ('red','blue'):
            png=io.BytesIO()
            Image.new('RGB',(8,6),color).save(png,'PNG')
            images.append(png.getvalue())
        self.image_available.return_value=True
        self.generate.side_effect=images
        first=self.native_call('generate_image',{'prompt':'A red square'})['choices'][0]['delta']['tool_calls'][0]
        second=self.native_call('generate_image',{'prompt':'A blue square'})['choices'][0]['delta']['tool_calls'][0]
        replies=[{'choices':[{'delta':{'tool_calls':[first,{**second,'id':'second','index':1}]},'finish_reason':'tool_calls'}]},
                 {'choices':[{'delta':{'content':'Here are both images.'},'finish_reason':'stop'}]}]
        with (patch.object(server,'process',None),
              patch.object(server.llama_continuation,'for_chat',return_value=None),
              patch.object(context_memory.Engine,'has_vision',return_value=True)):
            requests,wire=self.turn(1,modes=['image'],rounds=replies)
        self.assertEqual(self.generate.call_count,2)
        self.assertEqual(wire.count('"image_generated": true'),2)
        self.assertEqual(chat_history.generated_image(self.chat,1,1),images[0])
        self.assertEqual(chat_history.generated_image(self.chat,1,2),images[1])
        self.assertEqual([m['tool_call_id'] for m in requests[-1]['messages'][-2:]],['generate_image-1','second'])
        self.assertEqual([item['index'] for item in chat_history.page(self.chat)['turns'][0]['timeline']
                          if item['kind']=='generated_image'],[1,2])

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
