"""Send a suffix to a llama-server that supports Quantru's conversation state."""
from contextlib import contextmanager
from copy import deepcopy
import json
from threading import RLock
from uuid import uuid4

from . import llama_client


class Conversation:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.id = uuid4().hex
        self.messages = []
        self.revision = ''
        self.turn = None
        self.lock = RLock()

    def suffix_request(self, payload, tool_instructions):
        messages = payload['messages']
        keep = 0
        for saved, candidate in zip(self.messages, messages):
            if saved != candidate:
                break
            keep += 1
        request = {**payload, 'messages':messages[keep:], 'quantru_continuation':{
            'id':self.id, 'previous':self.revision if keep else '', 'keep':keep}}
        if request.get('tools'):
            request['quantru_scoped_tools'] = True
        if tool_instructions:
            request['quantru_tool_instructions'] = tool_instructions
        return request

    @contextmanager
    def open(self, path, payload, *, timeout, tool_instructions=None, turn=None):
        with self.lock:
            revision = uuid4().hex
            request = self.suffix_request(payload, tool_instructions)
            request['quantru_continuation']['revision'] = revision
            with self.endpoint.open(path, request, timeout=timeout) as result:
                self.messages = deepcopy(payload['messages'])
                self.revision = revision
                if turn is not None:self.turn = turn
                yield result

    def count(self, payload, tool_instructions=None):
        with self.lock:
            request = self.suffix_request(payload, tool_instructions)
            with self.endpoint.open('/v1/chat/completions/input_tokens', request, timeout=20) as result:
                return json.load(result)['input_tokens']

_lock = RLock()
_process = None
_supported = False
_conversations = {}


def release(process):
    global _process, _supported
    with _lock:
        if process is _process:
            _conversations.clear()
            _process = None
            _supported = False


def for_chat(process, connection, chat):
    """The native process owns the cached state, including after an image reload."""
    global _process, _supported
    if process is None or chat is None:
        return None
    endpoint = llama_client.endpoint(connection)
    with _lock:
        if process is not _process:
            with endpoint.open('/props', timeout=3) as response:
                _supported = json.load(response).get('quantru_continuation') == 1
            _conversations.clear()
            _process = process
        if not _supported:
            return None
        result = _conversations.pop(chat,None)
        if result is None:
            if len(_conversations)==32:
                del _conversations[next(iter(_conversations))]
            result = Conversation(endpoint)
        _conversations[chat] = result
        return result
