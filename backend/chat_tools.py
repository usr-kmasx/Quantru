"""Shared tool catalog and the separate authorization for one conversation turn."""
from . import image_generation, shell_tool

TOOLS = [
    image_generation.TOOL, shell_tool.TOOL, shell_tool.GALLERY_RESULTS_TOOL,
    shell_tool.VIEW_TOOL, shell_tool.GALLERY_TOOL,
]
INSTRUCTION = (
    'These are the chat tool definitions. Their presence does not grant permission. '
    'Use only the tools authorized by the application for the latest user turn. '
    'Earlier permissions do not carry over. Do not claim a tool ran without its confirmed result.'
)


def turn_context(allow_shell, allow_image, catalog=None, seq=None):
    if allow_shell:
        return '\n'.join((
            'Application authorization for this turn: shell only.',
            shell_tool.INSTRUCTION, shell_tool.GALLERY_RESULTS_INSTRUCTION,
            'If the model supports images, '+shell_tool.VIEW_INSTRUCTION,
        ))
    if allow_image:
        return '\n'.join((
            'Application authorization for this turn: image generation only.',
            image_generation.INSTRUCTION,
            image_generation.reference_instruction(catalog or {},seq),
        ))
    return 'Application authorization for this turn: no tools. Respond normally.'


def append_context(content, text):
    if not text:return content
    if isinstance(content,str):return content+'\n\n'+text
    return [*content,{'type':'text','text':text}]
