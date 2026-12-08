from contextlib import contextmanager
import io
import json
import unittest

from backend import chat_tools, exa, llama_continuation


class ModelEndpoint:
    def __init__(self):
        self.requests = []

    @contextmanager
    def open(self, path, data, *, timeout):
        self.requests.append(data)
        yield io.BytesIO()


def tool(name):
    return {'type': 'function', 'function': {'name': name}}


class ToolSelectionTests(unittest.TestCase):
    def test_only_changes_are_announced_in_menu_order(self):
        endpoint = ModelEndpoint()
        chat = llama_continuation.Conversation(endpoint)
        web = chat_tools.ToolPrompt('web', 'Web on', catalog=[tool('web_search')])
        image = chat_tools.ToolPrompt('image', 'Image on', catalog=[tool('generate_image')])
        shell = chat_tools.ToolPrompt('shell', 'Shell on', catalog=[tool('run_shell')])
        history = []

        def submit(entries, tools):
            history.append({'role': 'user', 'content': str(len(history))})
            payload = {'messages': history, 'tools': tools}
            with chat.open('/v1/chat/completions', payload, timeout=1,
                           tool_prompt=chat_tools.ToolSelection(entries)):
                pass
            return endpoint.requests[-1]

        first = submit((web, image), web.catalog + image.catalog)
        self.assertEqual(first['quantru_persistent_instructions'], 'Web on\n\nImage on')
        change = submit((web, chat_tools.ToolPrompt(notice='Image off'), shell),
                        web.catalog + shell.catalog)
        self.assertEqual(change['quantru_persistent_instructions'], 'Image off\n\nShell on')
        self.assertEqual(change['quantru_activation_tools'], shell.catalog)
        self.assertEqual(change['messages'], history[-1:])
        repeat = submit((web, shell), web.catalog + shell.catalog)
        self.assertNotIn('quantru_persistent_instructions', repeat)
        self.assertNotIn('quantru_announce_tools', repeat)


class ExaTests(unittest.TestCase):
    def test_session_and_streaming_result(self):
        requests = []

        def open_response(request, timeout):
            body = json.loads(request.data)
            requests.append((request, body))
            if body['method'] == 'initialize':
                data = {'id': body['id'], 'result': {'protocolVersion': '2025-11-25'}}
            elif body['method'] == 'notifications/initialized':
                return Response(b'', {'Content-Type': 'application/json'})
            else:
                data = {'id': body['id'], 'result': {'content': [{'type': 'text', 'text': 'A source https://example.com'}]}}
            return Response(('event: message\ndata: '+json.dumps(data)+'\n\n').encode(),
                            {'Content-Type': 'text/event-stream', 'MCP-Session-Id': 'session'})

        client = exa.Client(open_response)
        self.assertIn('https://example.com', client.call('web_search_exa', {'query': 'test', 'objective': 'sources'}, 500))
        self.assertEqual([body['method'] for _, body in requests], ['initialize', 'notifications/initialized', 'tools/call'])
        self.assertEqual(requests[2][0].get_header('Mcp-session-id'), 'session')
        self.assertEqual(requests[2][0].get_header('Mcp-protocol-version'), '2025-11-25')

    def test_fetch_rejects_local_and_credential_urls(self):
        for url in ('file:///etc/hosts', 'https://127.0.0.1', 'https://user:pass@example.com', 'https://localhost'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                exa.arguments('web_fetch_exa', {'urls': [url]}, 1000)


class Response(io.BytesIO):
    def __init__(self, data, headers):
        super().__init__(data)
        self.headers = headers
