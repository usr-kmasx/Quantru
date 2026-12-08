from contextlib import ExitStack
import io
import unittest
from unittest.mock import Mock, patch

import server


class ModelUnloadTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.process = Mock()
        self.process.poll.return_value = None
        for name, value in {'process':self.process,'sleeping':False,'loading':False,
                            'active_requests':0,'image_busy':False,'last_activity':server.time.monotonic(),
                            'first_wake':False}.items():
            stack.enter_context(patch.object(server,name,value))
        stack.enter_context(patch.object(server.voice_capture,'session',None))
        stack.enter_context(patch.object(server.shell_tool,'sessions',{}))
        self.clear = stack.enter_context(patch.object(server.engine,'clear_active'))
        self.stop = stack.enter_context(patch.object(server,'stop_engine'))

    def test_manual_unload_ignores_the_inactivity_timer(self):
        self.assertFalse(server.unload_if_idle())
        self.assertEqual(server.unload_model(),'unloaded')
        self.stop.assert_called_once_with(self.process)
        self.clear.assert_called_once()
        self.assertTrue(server.sleeping)
        self.assertIsNone(server.process)
        self.assertFalse(server.loading)
        self.assertEqual(server.unload_model(),'sleeping')

    def test_busy_model_is_not_unloaded(self):
        with patch.object(server,'active_requests',1):
            self.assertEqual(server.unload_model(),'busy')
        self.stop.assert_not_called()
        self.assertIs(server.process,self.process)

    def test_failed_unload_leaves_the_model_available(self):
        self.stop.side_effect=OSError('Could not terminate child.')
        with self.assertRaises(OSError):
            server.unload_model()
        self.assertIs(server.process,self.process)
        self.assertFalse(server.sleeping)
        self.assertFalse(server.loading)

    def test_next_chat_request_reloads_after_unload(self):
        server.unload_model()
        handler=object.__new__(server.Handler)
        handler.path='/v1/chat/completions'
        handler.request_allowed=lambda:True
        handler.proxy_chat=Mock()
        with (patch.object(server.settings,'configured',return_value=True),
              patch.object(server.settings,'missing_paths',return_value=[]),
              patch.object(server.engine,'start',return_value=self.process) as start):
            handler.do_POST()
        start.assert_called_once()
        handler.proxy_chat.assert_called_once()
        self.assertFalse(server.sleeping)
        self.assertEqual(server.active_requests,0)

    def test_unload_route_requires_desktop_authorization(self):
        handler=object.__new__(server.Handler)
        handler.path='/api/model/unload'
        handler.request_allowed=lambda:True
        handler.local_shell_request=lambda:False
        handler.json_response=Mock()
        handler.do_POST()
        self.assertEqual(handler.json_response.call_args.args[0],403)
        self.stop.assert_not_called()
        handler.local_shell_request=lambda:True
        handler.headers={'Content-Length':'2'}
        handler.rfile=io.BytesIO(b'{}')
        handler.do_POST()
        handler.json_response.assert_called_with(200,{'status':'unloaded'})
