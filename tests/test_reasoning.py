import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend import reasoning, settings

QWEN_TEMPLATE = """
{%- set reasoning_effort = reasoning_effort | default(none) -%}
{%- if reasoning_effort is not none and reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}
    {{- raise_exception('Unexpected reasoning effort') -}}
{%- endif -%}
"""


class ReasoningRefreshTests(unittest.TestCase):
    def test_explicit_template_allowlist_exposes_named_effort_in_standby(self):
        config = {**settings.DEFAULTS, 'model': 'fixture.gguf'}
        with patch.object(reasoning, '_cache', {}), patch.object(reasoning, 'gguf_metadata', return_value={'tokenizer.chat_template': QWEN_TEMPLATE}):
            caps = reasoning.capabilities(config, 1234, refresh=True)
            self.assertEqual(caps['native'], ['low', 'high', 'xhigh'])
            self.assertFalse(caps['unlimited_default'])
            payload = {}
            reasoning.apply(payload, 'xhigh', caps, config)
            self.assertEqual(payload['chat_template_kwargs']['reasoning_effort'], 'xhigh')
            self.assertNotIn('thinking_budget_tokens', payload)

    def test_runtime_falls_back_to_template_and_honors_rejected_levels(self):
        config = {**settings.DEFAULTS, 'model': 'fixture.gguf'}
        process = SimpleNamespace(pid=12, poll=lambda: None)
        props = {'chat_template': QWEN_TEMPLATE, 'chat_template_caps': {
            'reasoning_effort_levels': [], 'reasoning_effort_rejected': ['low'],
        }}
        with patch.object(reasoning, '_cache', {}), patch.object(reasoning.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(props).encode())):
            self.assertEqual(reasoning.capabilities(config, 1234, process, refresh=True)['native'], ['high', 'xhigh'])

    def test_explicit_refresh_rechecks_running_engine_but_generation_uses_cache(self):
        config = {**settings.DEFAULTS, 'model': 'fixture.gguf'}
        process = SimpleNamespace(pid=12, poll=lambda: None)
        responses = [
            io.BytesIO(b'{"chat_template_caps":{"reasoning_effort_levels":["low"]}}'),
            io.BytesIO(b'{"chat_template_caps":{"reasoning_effort_levels":["high"]}}'),
        ]
        with patch.object(reasoning, '_cache', {}), patch.object(reasoning.urllib.request, 'urlopen', side_effect=responses) as fetch:
            self.assertEqual(reasoning.capabilities(config, 1234, process, refresh=True)['native'], ['low'])
            self.assertEqual(reasoning.capabilities(config, 1234, process)['native'], ['low'])
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(reasoning.capabilities(config, 1234, process, refresh=True)['native'], ['high'])
            self.assertEqual(reasoning.capabilities(config, 1234, process)['native'], ['high'])
            self.assertEqual(fetch.call_count, 2)

    def test_opening_with_a_sleeping_model_does_not_contact_the_engine(self):
        config = {**settings.DEFAULTS, 'model': 'fixture.gguf'}
        with patch.object(reasoning, '_cache', {}), patch.object(reasoning.urllib.request, 'urlopen') as fetch:
            result = reasoning.capabilities(config, 1234, refresh=True)
            fetch.assert_not_called()
            self.assertEqual(result['revision'], reasoning.revision(config))
