import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend import engine, settings
import server


class AdvancedSettingsTests(unittest.TestCase):
    def test_switch_preserves_both_saved_profiles(self):
        normal = settings.validate({'context': 4096}, check_files=False)
        overrides = {'--temp': [['--temp', '0.65']]}
        advanced = settings.profile_candidate(normal, {'advanced': {'enabled': True, 'overrides': overrides}})
        self.assertEqual(advanced['context'], 4096)
        self.assertTrue(settings.advanced_enabled(advanced))
        restored = settings.profile_candidate(advanced, {'context': 6144})
        self.assertEqual(restored['context'], 6144)
        self.assertFalse(settings.advanced_enabled(restored))
        self.assertEqual(restored['advanced']['overrides'], overrides)
        with TemporaryDirectory() as directory:
            with patch.object(settings, 'FILE', Path(directory) / 'settings.json'), patch.object(settings, 'ROOT', Path(directory)):
                settings.save(restored)
                self.assertEqual(settings.load(), restored)

    def test_native_advanced_endpoint_and_path(self):
        from backend import llama_client

        endpoint = llama_client.from_overrides({
            '--port': [['--port', '9941']],
            '--host': [['--host', '::']],
            '--api-prefix': [['--api-prefix', '/llama']],
            '--api-key': [['--api-key', 'fixture-key,other-key']],
        }, {})
        with patch.object(endpoint.opener, 'open', return_value=io.BytesIO(b'{}')) as upstream:
            endpoint.open('/props', timeout=2)
        request = upstream.call_args.args[0]
        self.assertEqual(request.full_url, 'http://[::1]:9941/llama/props')
        self.assertEqual(request.get_header('Authorization'), 'Bearer fixture-key')
        self.assertEqual(llama_client.from_overrides({}, {}).base, 'http://127.0.0.1:9931')

    def test_advanced_completion_uses_native_defaults_and_live_context(self):
        options = {'--ctx-size': [['--ctx-size', '0']]}
        active = {**settings.DEFAULTS, 'advanced': {'enabled': True, 'overrides': options}}
        handler = object.__new__(server.Handler)
        incoming = json.dumps({'messages': [{'role': 'user', 'content': 'Hello'}], 'stream': True}).encode()
        handler.headers = {'Content-Length': str(len(incoming))}
        handler.rfile = io.BytesIO(incoming)
        handler.wfile = io.BytesIO()
        handler.is_desktop = lambda: True
        handler.send_response = lambda *_: None
        handler.send_header = lambda *_: None
        handler.end_headers = lambda: None
        reply = io.BytesIO(b'data: [DONE]\n\n')
        reply.status = 200
        reply.headers = {}
        with patch.object(engine, 'connection', return_value=9931), patch.object(
            engine, 'effective_config', return_value={**active, 'context': 32768}
        ) as effective, patch.object(server.token_stats.TokenStats, 'for_engine', return_value=server.token_stats.TokenStats()), patch.object(server.urllib.request, 'urlopen', return_value=reply) as upstream:
            handler.proxy_chat(active)
        effective.assert_called_once_with(active)
        request = upstream.call_args.args[0]
        self.assertEqual(request.full_url, 'http://127.0.0.1:9931/v1/chat/completions')
        payload = json.loads(request.data)
        self.assertTrue(payload['stream'])
        for key in ('temperature', 'top_k', 'top_p', 'min_p', 'repeat_penalty', 'cache_prompt', 'max_tokens', 'chat_template_kwargs'):
            self.assertNotIn(key, payload)
