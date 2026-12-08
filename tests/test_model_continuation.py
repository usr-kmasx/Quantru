from contextlib import contextmanager
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend import engine
from backend.chat_tools import ToolPrompt
from backend.llama_continuation import Conversation


def message(role, content):
    return {'role': role, 'content': content}


class Engine:
    def __init__(self):
        self.requests = []

    @contextmanager
    def open(self, path, data=None, *, timeout):
        self.requests.append((path, data))
        yield io.BytesIO(json.dumps({'input_tokens': 20}).encode())


class ConversationTests(unittest.TestCase):
    def test_toggling_tools_only_uploads_new_messages(self):
        engine = Engine()
        chat = Conversation(engine)
        first = [message('user', 'Hello')]
        with chat.open('/v1/chat/completions', {'messages': first}, timeout=1):
            pass
        first_revision = engine.requests[-1][1]['quantru_continuation']['revision']

        new_messages = [message('assistant', 'Hi'), message('user', 'Do a lookup')]
        tools = [{'type': 'function', 'function': {'name': 'lookup'}}]
        lookup = ToolPrompt(mode='lookup',activation='Lookup enabled.',details='Index A')
        with chat.open('/v1/chat/completions', {'messages': first + new_messages, 'tools': tools},
                       timeout=1, tool_prompt=lookup):
            pass
        active = engine.requests[-1][1]
        self.assertEqual(active['messages'], new_messages)
        self.assertEqual(active['quantru_continuation']['previous'], first_revision)
        self.assertEqual(active['quantru_continuation']['keep'], 1)
        self.assertEqual(active['quantru_persistent_instructions'], 'Lookup enabled.\n\nIndex A')
        self.assertTrue(active['quantru_announce_tools'])
        self.assertTrue(active['quantru_scoped_tools'])

        again=message('user','Look up another item')
        active_messages=first + new_messages + [again]
        with chat.open('/v1/chat/completions',{'messages':active_messages,'tools':tools},timeout=1,tool_prompt=lookup):
            pass
        active_again=engine.requests[-1][1]
        self.assertEqual(active_again['messages'],[again])
        self.assertTrue(active_again['quantru_scoped_tools'])
        self.assertNotIn('quantru_announce_tools',active_again)
        self.assertNotIn('quantru_persistent_instructions',active_again)

        next_message = message('user', 'Thanks')
        disabled_messages = active_messages + [next_message]
        with chat.open('/v1/chat/completions', {'messages': disabled_messages}, timeout=1,
                       tool_prompt=ToolPrompt(notice='Tool disabled.')):
            pass
        disabled = engine.requests[-1][1]
        self.assertEqual(disabled['messages'], [next_message])
        self.assertEqual(disabled['quantru_continuation']['keep'], 4)
        self.assertNotIn('tools', disabled)
        self.assertEqual(disabled['quantru_persistent_instructions'], 'Tool disabled.')

        ordinary = message('user', 'Goodbye')
        with chat.open('/v1/chat/completions', {'messages': disabled_messages + [ordinary]}, timeout=1):
            pass
        followup = engine.requests[-1][1]
        self.assertEqual(followup['messages'],[ordinary])
        self.assertNotIn('quantru_persistent_instructions',followup)

    def test_details_can_change_without_reannouncing_tool(self):
        engine=Engine()
        chat=Conversation(engine)
        messages=[message('user','Read the first block.')]
        tools=[{'type':'function','function':{'name':'read_code'}}]
        with chat.open('/v1/chat/completions',{'messages':messages,'tools':tools},timeout=1,
                       tool_prompt=ToolPrompt('pencil','Pencil active.','Selected block A')):
            pass
        next_user=message('user','Read the other block.')
        with chat.open('/v1/chat/completions',{'messages':messages+[next_user],'tools':tools},timeout=1,
                       tool_prompt=ToolPrompt('pencil','Pencil active.','Selected block B')):
            pass
        request=engine.requests[-1][1]
        self.assertEqual(request['messages'],[next_user])
        self.assertEqual(request['quantru_persistent_instructions'],'Selected block B')
        self.assertNotIn('quantru_announce_tools',request)

    def test_counting_uses_the_same_prefix_without_advancing_it(self):
        engine = Engine()
        chat = Conversation(engine)
        first = [message('user', 'Hello')]
        with chat.open('/v1/chat/completions', {'messages': first}, timeout=1):
            pass
        revision = engine.requests[-1][1]['quantru_continuation']['revision']
        second = first + [message('assistant', 'Hi'), message('user', 'Next')]
        self.assertEqual(chat.count({'messages': second}), 20)
        path, count = engine.requests[-1]
        self.assertEqual(path, '/v1/chat/completions/input_tokens')
        self.assertEqual(count['messages'], second[1:])
        self.assertEqual(count['quantru_continuation'], {'id': chat.id, 'previous': revision, 'keep': 1})
        with chat.open('/v1/chat/completions', {'messages': second}, timeout=1):
            pass
        self.assertEqual(engine.requests[-1][1]['quantru_continuation']['previous'], revision)

    def test_background_update_preserves_installed_continuation(self):
        with TemporaryDirectory() as directory:
            root=Path(directory)
            current=root/'b13072'
            current.mkdir()
            (root/'current').symlink_to(current.name)
            companion=root/'continuation'/current.name
            companion.mkdir(parents=True)
            (companion/'llama-server').touch()
            releases=[{'tag_name':'b13073','draft':False,'assets':[
                {'name':'llama-bin-ubuntu-vulkan-x64.tar.gz','browser_download_url':'https://example.invalid/runtime.tar.gz'}]}]
            response=io.BytesIO(json.dumps(releases).encode())
            with (patch.object(engine,'ROOT',root),patch.object(engine.urllib.request,'urlopen',return_value=response),
                  patch.object(engine.subprocess,'run') as download):
                engine.check_update()
            self.assertEqual((root/'current').resolve(),current)
            self.assertFalse((root/'b13073').exists())
            download.assert_not_called()
