"""Model-facing definitions for tools selected in the chat."""
from dataclasses import dataclass
from threading import Lock

from . import shell_tool

SHELL_TOOLS = [
    shell_tool.TOOL, shell_tool.GALLERY_RESULTS_TOOL,
    shell_tool.VIEW_TOOL, shell_tool.GALLERY_TOOL,
]
SHELL_INSTRUCTION = '\n'.join((shell_tool.INSTRUCTION,shell_tool.GALLERY_RESULTS_INSTRUCTION,
                               'If the model supports images, '+shell_tool.VIEW_INSTRUCTION))
_mode_lock = Lock()
_active_modes = {}
ORDER = ('web', 'image', 'shell', 'pencil')
_deactivation_notices = {
    'web': 'A ferramenta Web foi desativada.',
    'image': '@image foi desativada.',
    'shell': '@shell foi desativada.',
    'pencil': 'O lápis foi desativado.',
}


def selection(chat, entries):
    with _mode_lock:
        previous = _active_modes.get(chat, ())
    return ToolSelection(tuple(entries.get(mode) or ToolPrompt(notice=_deactivation_notices[mode])
                               for mode in ORDER if mode in entries or mode in previous))


def record_delivered_mode(chat, modes):
    with _mode_lock:
        _active_modes.pop(chat, None)
        if modes:
            if len(_active_modes) == 32:
                del _active_modes[next(iter(_active_modes))]
            _active_modes[chat] = modes


def request_instructions(*parts):
    return '\n\n'.join(text for text in parts if text) or None


@dataclass(frozen=True)
class ToolPrompt:
    mode: str | None = None
    activation: str | None = None
    details: str | None = None
    notice: str | None = None
    temporary: str | None = None
    catalog: list[dict] | None = None

    def legacy(self, has_tools):
        active = (self.activation, self.details, self.temporary) if has_tools else ()
        return request_instructions(self.notice, *active)


@dataclass(frozen=True)
class ToolSelection:
    entries: tuple[ToolPrompt, ...]

    @property
    def modes(self):
        return tuple(entry.mode for entry in self.entries if entry.mode)

    def without_notices(self):
        return ToolSelection(tuple(entry for entry in self.entries if entry.mode))

    def legacy(self, has_tools):
        return request_instructions(*(entry.legacy(has_tools) for entry in self.entries))


def append_context(content, text):
    if not text:return content
    if isinstance(content,str):return content+'\n\n'+text
    return [*content,{'type':'text','text':text}]


def add_turn_instructions(messages, instructions):
    if not instructions:return messages
    index=next((i for i in range(len(messages)-1,-1,-1) if messages[i]['role']=='user'),None)
    if index is None:return messages
    updated=messages[:]
    updated[index]={**messages[index],'content':append_context(messages[index]['content'],instructions)}
    return updated
