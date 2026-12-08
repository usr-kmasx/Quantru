import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend import engine, settings
import server


def option(flag, *values):
    return [[flag, *values]]


class SavedLlamaProfileTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(settings, 'ROOT', self.folder))
        self.enterContext(patch.object(settings, 'FILE', self.folder / 'settings.json'))
        self.enterContext(patch.object(engine, 'ROOT', self.folder))
        self.enterContext(patch.object(server, 'config', settings.load()))
        self.enterContext(patch.object(server, 'active_requests', 0))
        self.enterContext(patch.object(server, 'loading', False))
        self.enterContext(patch.object(server, 'sleeping', True))
        self.enterContext(patch.object(server.voice_capture, 'session', None))
        self.enterContext(patch.object(server, 'stop_engine'))
        self.start = self.enterContext(patch.object(engine, 'start'))

    def fake_request(self, method, payload):
        body = json.dumps(payload).encode()
        handler = object.__new__(server.Handler)
        handler.headers = type('Headers', (dict,), {'get_content_type': lambda _: 'application/json'})(
            {'Content-Length': str(len(body))}
        )
        handler.rfile = io.BytesIO(body)
        handler.is_desktop = lambda: True
        handler.json_response = lambda code, data: (code, data)
        return getattr(handler, method)()

    def test_save_select_rename_and_delete_leave_applied_settings_alone(self):
        options = [{'key': '--model', 'arguments': ['FILE'], 'flags': ['--model']},
                   {'key': '--temp', 'arguments': ['N'], 'flags': ['--temp']}]
        draft = {'--model': option('--model', str(self.folder / 'Example.gguf')), '--temp': option('--temp', '0.55')}
        with patch.object(server.llama_options, 'catalog', return_value=options):
            create_code, new = self.fake_request('saved_llama_profiles', {'action': 'create', 'overrides': draft})
            _, second = self.fake_request('saved_llama_profiles', {'action': 'create', 'overrides': draft})
            profile_id = new['profile']['id']
            load_code, opened = self.fake_request('saved_llama_profiles', {'action': 'load', 'id': profile_id})
            rename_code, named = self.fake_request('saved_llama_profiles', {'action': 'rename', 'id': profile_id, 'name': 'Writing'})
            delete_code, remaining = self.fake_request('saved_llama_profiles', {'action': 'delete', 'id': profile_id})
        self.assertEqual([create_code, load_code, rename_code, delete_code], [200] * 4)
        self.assertEqual(new['profile']['name'], 'Example')
        self.assertEqual(second['profile']['name'], 'Example (2)')
        self.assertEqual(opened['profile']['overrides'], draft)
        self.assertEqual(named['profile']['name'], 'Writing')
        self.assertEqual([p['name'] for p in remaining['profiles']], ['Example (2)'])
        self.assertFalse(settings.FILE.exists())
        self.assertFalse(settings.advanced_enabled(server.config))
        self.start.assert_not_called()

    def test_applying_profile_preserves_missing_paths_and_waits_for_the_main_model(self):
        options = [{'key': '--model', 'arguments': ['FILE'], 'flags': ['--model']},
                   {'key': '--mmproj', 'arguments': ['FILE'], 'flags': ['--mmproj']}]
        missing = self.folder / 'Offline.gguf'
        projector = self.folder / 'Offline projector.gguf'
        draft = {'--model': option('--model', str(missing)), '--mmproj': option('--mmproj', str(projector))}
        with patch.object(server.llama_options, 'catalog', return_value=options):
            code, result = self.fake_request('saved_llama_profiles', {'action': 'create', 'overrides': draft})
            self.assertEqual(code, 200)
            profile_id = result['profile']['id']
            code, result = self.fake_request('apply_settings', {
                'advanced': {'enabled': True, 'overrides': draft, 'profile_id': profile_id}
            })
        self.assertEqual(code, 200)
        self.assertEqual(result['config']['advanced']['overrides'], draft)
        self.assertFalse(settings.configured(server.config))
        self.assertEqual(settings.missing_paths(server.config), [])
        missing.touch()
        self.assertTrue(settings.configured(settings.load()))
        self.assertEqual(settings.advanced_overrides(settings.load()), {'--model': draft['--model']})
        projector.touch()
        self.assertEqual(settings.advanced_overrides(settings.load()), draft)
        self.start.assert_not_called()

    def test_missing_auxiliary_is_skipped_without_discarding_usable_files(self):
        main = self.folder / 'chat.gguf'
        adapter = self.folder / 'style.gguf'
        main.touch()
        adapter.touch()
        draft = {
            '--model': option('--model', str(main)),
            '--mmproj': option('--mmproj', 'missing-projector.gguf'),
            '--spec-draft-model': option('--spec-draft-model', 'missing-draft.gguf'),
            '--spec-type': option('--spec-type', 'draft-simple,ngram-simple'),
            '--lora-scaled': option('--lora-scaled', f'{adapter}:0.7,missing-lora.gguf:1.0'),
        }
        config = settings.validate({'advanced': {'enabled': True, 'overrides': draft, 'profile_id': 'a' * 32}})
        self.assertEqual(settings.advanced_overrides(config), {
            '--model': draft['--model'],
            '--spec-type': option('--spec-type', 'ngram-simple'),
            '--lora-scaled': option('--lora-scaled', f'{adapter}:0.7'),
        })
        self.assertEqual(config['advanced']['overrides'], draft)
        self.assertTrue(settings.configured(config))

    def test_a_split_model_waits_for_all_shards(self):
        first = self.folder / 'Example-00001-of-00002.gguf'
        first.touch()
        options = {'--model': option('--model', str(first))}
        config = settings.validate({'advanced': {'enabled': True, 'overrides': options, 'profile_id': 'b' * 32}})
        self.assertFalse(settings.configured(config))
        (self.folder / 'Example-00002-of-00002.gguf').touch()
        self.assertTrue(settings.configured(config))
        self.assertEqual(settings.advanced_overrides(config), options)
