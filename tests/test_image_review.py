import base64
import io
import json
import unittest
from unittest.mock import patch

from PIL import Image
from backend import chat_sync, image_generation
import server


def pixels():
    output=io.BytesIO()
    Image.new('RGB',(8,6),(120,40,10)).save(output,'PNG')
    return output.getvalue()


def sse(*events):
    return io.BytesIO(b''.join(('data: '+json.dumps(item)+'\n\n').encode() for item in events)+b'data: [DONE]\n\n')


class ImageReviewTests(unittest.TestCase):
    def run_image_turn(self, vision, fail_review=False):
        handler=object.__new__(server.Handler)
        handler.live_chat='test-image-review'
        chat_sync.start(handler.live_chat,1,'owner')
        self.addCleanup(chat_sync.finish,handler.live_chat,'owner')
        handler.wfile=io.BytesIO()
        handler.send_response=lambda *_:None
        handler.send_header=lambda *_:None
        handler.end_headers=lambda:None
        image=pixels()
        requests=[]
        stored=[]
        arguments=json.dumps({'prompt':'a cabin in the snow'})

        def upstream(req, timeout):
            data=json.loads(req.data)
            requests.append(data)
            if len(requests)==1:
                return sse({'choices':[{'delta':{'reasoning_content':'Preparing the image.'}}]},
                           {'choices':[{'delta':{'tool_calls':[{'index':0,'id':'image-1','function':{
                    'name':'generate_image','arguments':arguments}}]},'finish_reason':'tool_calls'}]})
            self.assertTrue(vision)
            self.assertNotIn(b'"image_generated": true',handler.wfile.getvalue())
            self.assertEqual(stored,[])
            self.assertEqual(data['tool_choice'],'none')
            self.assertEqual(data['messages'][-2]['tool_calls'][0]['id'],'image-1')
            result=data['messages'][-1]
            self.assertEqual(result['role'],'tool')
            self.assertEqual(result['tool_call_id'],'image-1')
            self.assertEqual(base64.b64decode(result['content'][1]['image_url']['url'].split(',',1)[1]),image)
            if fail_review:raise RuntimeError('Vision unavailable.')
            return sse({'choices':[{'delta':{'reasoning_content':'Inspecting the pixels.'}}]},
                       {'choices':[{'delta':{'content':'I can see a cabin in the snow.'},'finish_reason':'stop'}]})

        with (patch.object(server,'active_requests',1),patch.object(server,'image_busy',False),
              patch.object(server,'process',None),patch.object(server,'stop_engine'),
              patch.object(server.engine,'start',return_value=object()),
              patch.object(server.llama_continuation,'for_chat',return_value=None),
              patch.object(server.voice_capture,'session',None),
              patch.object(image_generation,'available',return_value=True),
              patch.object(image_generation,'reference_catalog',return_value={}),
              patch.object(image_generation,'generate',return_value=image),
              patch.object(server.chat_history,'store_image',side_effect=lambda *args:stored.append(args)),
              patch.object(server.token_stats.TokenStats,'for_engine',return_value=server.token_stats.TokenStats()),
              patch.object(server.context_memory.Engine,'has_vision',return_value=vision),
              patch.object(server.context_memory.Engine,'count',return_value=300),
              patch.object(server.urllib.request,'urlopen',side_effect=upstream)):
            handler.image_chat({'messages':[{'role':'user','content':'Generate a cabin in the snow.'}],
                                'stream':True},{'chat':'test-image-review','seq':1},{'context':4096})
        self.assertEqual(len(stored),1)
        self.assertEqual(stored[0][2],image)
        wire=handler.wfile.getvalue().decode()
        self.assertEqual(wire.count('"image_generated": true'),1)
        self.assertIn('data: [DONE]',wire)
        return requests,wire

    def test_vision_review_receives_pixels_before_publication(self):
        requests,wire=self.run_image_turn(vision=True)
        self.assertEqual(len(requests),2)
        self.assertLess(wire.index('"image_generated": true'),wire.index('Inspecting the pixels.'))
        self.assertLess(wire.index('Inspecting the pixels.'),wire.index('I can see a cabin'))
        timeline=chat_sync.get('test-image-review')['timeline']
        self.assertEqual([item['kind'] for item in timeline],['thinking','generated_image','thinking','text'])

    def test_text_model_publishes_without_review(self):
        requests,_=self.run_image_turn(vision=False)
        self.assertEqual(len(requests),1)

    def test_review_failure_still_publishes_generated_image(self):
        requests,wire=self.run_image_turn(vision=True,fail_review=True)
        self.assertEqual(len(requests),2)
        self.assertLess(wire.index('"image_generated": true'),wire.index('could not finish inspecting'))
