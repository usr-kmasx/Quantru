"""Send a suffix to a llama-server that supports Quantru's conversation state."""
from contextlib import contextmanager
from copy import deepcopy
import json
from threading import RLock
from typing import NamedTuple
from uuid import uuid4

from . import chat_tools, llama_client


class ToolScope(NamedTuple):
    activation_index: int
    details: str | None
    details_index: int


class Conversation:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.id = uuid4().hex
        self.messages = []
        self.revision = ''
        self.turn = None
        self.tool_scope = {}
        self.tool_exchanges = None
        self.lock = RLock()

    def suffix_request(self, payload, tool_prompt):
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
        scope = self.tool_scope.copy()
        if tool_prompt is None:
            return request, scope

        entries = tool_prompt.entries if isinstance(tool_prompt,chat_tools.ToolSelection) else (tool_prompt,)
        modes = {entry.mode for entry in entries if entry.mode}
        scope = {mode: state for mode, state in scope.items() if mode in modes}
        notes, temporary, catalog = [], [], []
        armed = bool(request.get('tools')) and request.get('tool_choice') != 'none'
        index = next((i for i in range(len(messages)-1,-1,-1) if messages[i]['role']=='user'),None)
        for entry in entries:
            if entry.notice:
                notes.append(entry.notice)
            if not entry.mode or index is None or not request.get('tools'):
                continue
            if entry.temporary:
                temporary.append(entry.temporary)
            if not armed:
                continue
            state = scope.get(entry.mode)
            if state is None or state.activation_index >= keep:
                request['quantru_announce_tools'] = True
                catalog.extend(entry.catalog if entry.catalog is not None else request['tools'])
                notes.append(entry.activation)
                state = ToolScope(index,None,index)
            if entry.details != state.details or state.details_index >= keep:
                notes.append(entry.details)
                state = ToolScope(state.activation_index,entry.details,index)
            scope[entry.mode] = state
        if catalog and catalog != request.get('tools'):
            request['quantru_activation_tools'] = catalog
        note = chat_tools.request_instructions(*notes)
        if note:
            request['quantru_persistent_instructions'] = note
        if temporary:
            request['quantru_tool_instructions'] = chat_tools.request_instructions(*temporary)
        return request, scope

    @contextmanager
    def open(self, path, payload, *, timeout, tool_prompt=None, turn=None):
        with self.lock:
            revision = uuid4().hex
            request, scope = self.suffix_request(payload, tool_prompt)
            request['quantru_continuation']['revision'] = revision
            with self.endpoint.open(path, request, timeout=timeout) as result:
                self.messages = deepcopy(payload['messages'])
                self.revision = revision
                self.tool_scope = scope
                if turn is not None:self.turn = turn
                yield result

    def count(self, payload, tool_prompt=None):
        with self.lock:
            request, _ = self.suffix_request(payload, tool_prompt)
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
                _supported = json.load(response).get('quantru_continuation') == 2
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
