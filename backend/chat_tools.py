"""Model-facing definitions for the tool selected in the chat."""
from threading import Lock

from . import image_generation, shell_tool

SHELL_TOOLS = [
    shell_tool.TOOL, shell_tool.GALLERY_RESULTS_TOOL,
    shell_tool.VIEW_TOOL, shell_tool.GALLERY_TOOL,
]
_mode_lock = Lock()
_active_modes = {}
_deactivation_notices = {
    'image': '@image foi desativada.',
    'shell': '@shell foi desativada.',
    'pencil': 'O lápis foi desativado.',
}


def deactivation_notice(chat, mode):
    with _mode_lock:
        previous = _active_modes.get(chat)
    return _deactivation_notices.get(previous) if previous != mode else None


def record_delivered_mode(chat, mode):
    with _mode_lock:
        _active_modes.pop(chat, None)
        if mode is not None:
            if len(_active_modes) == 32:
                del _active_modes[next(iter(_active_modes))]
            _active_modes[chat] = mode


def request_instructions(active, notice):
    return '\n\n'.join(text for text in (notice, active) if text) or None


def turn_context(allow_shell, allow_image, catalog=None, seq=None):
    if allow_shell:
        return '\n'.join((
            shell_tool.INSTRUCTION, shell_tool.GALLERY_RESULTS_INSTRUCTION,
            'If the model supports images, '+shell_tool.VIEW_INSTRUCTION,
        ))
    if allow_image:
        return '\n'.join((
            image_generation.INSTRUCTION,
            image_generation.reference_instruction(catalog or {},seq),
        ))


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
