"""Options and explicit command-line overrides for the installed llama-server."""

from copy import deepcopy
from functools import lru_cache
import os
from pathlib import Path
import re
import stat
import subprocess
from threading import Lock


_GROUP = re.compile(r'^----- (.+) -----$')
_FLAG = r'-{1,2}[A-Za-z0-9][A-Za-z0-9_.-]*'
_FLAGS = re.compile(rf'^({_FLAG}(?:,\s*{_FLAG})*)(?=\s|$)')
_PLACEHOLDER = re.compile(r'(?:<[^>]*>|\[[^\]]*\]|\{[^}]*\}|[^\s<\[{])+')
_COMMANDS = {'--help', '--usage', '--version', '--cache-list', '--completion-bash', '--list-devices'}
_NEGATIVE_SHORT = {'-nkvo', '-nr', '-no-kvu', '-nocb', '-no-ag'}
_ALIASES = {'--ple': '--shard'}
_SECRET = {'--hf-token', '--api-key', '--connect-code', '--mcp-servers-json'}
_PICKERS = {
    **dict.fromkeys(('--model', '--mmproj', '--spec-draft-model'), 'gguf'),
    **dict.fromkeys((
        '--api-key-file', '--chat-template-file', '--grammar-file', '--json-schema-file',
        '--log-file', '--lookup-cache-dynamic', '--lookup-cache-static', '--mcp-servers-config',
        '--models-preset', '--ssl-cert-file', '--ssl-key-file', '--ui-config-file',
    ), 'file'),
    **dict.fromkeys((
        '--log-prompts-dir', '--media-path', '--models-dir', '--path', '--slot-save-path',
        '--video-ffmpeg-dir',
    ), 'directory'),
}
_REPEATABLE = {
    '--alias', '--api-key', '--api-key-file', '--control-vector', '--control-vector-scaled',
    '--dry-sequence-breaker', '--logit-bias', '--lora', '--lora-scaled', '--override-kv',
    '--override-tensor', '--reverse-prompt', '--shard', '--spec-draft-override-tensor',
    '--spec-type', '--tags',
}


def _documented_default(description):
    # The help wraps prose, options and environment-variable hints separately.
    prose = ' '.join(line.strip() for line in description.splitlines()
                     if not line.lstrip().startswith('(env:'))
    match = re.search(r'\bdefault:\s*((?:[^()]|\([^()]*\))*)', prose, re.IGNORECASE)
    if match:
        value = match[1].strip()
        quoted = re.fullmatch(r"(['\"])(.*?)\1(?:\s+\(.*\))?", value)
        if quoted:
            return quoted[2]
        # Numeric values and booleans may be followed by an explanatory clause.
        return re.split(r'(?<=\d)\s*[,;=]\s+|(?<=\d)\s+-\s+|(?<=enabled),\s+', value, maxsplit=1)[0]
    choice = re.search(r'^-\s+([^\n]+?)\s+\(default\):', description, re.MULTILINE)
    if choice:
        return choice[1]
    fallback = re.search(r'\bdefaults to (\S+) unless\b', prose, re.IGNORECASE)
    return fallback[1] if fallback else None


def _help_rows(help_text):
    group = 'common params'
    flags = []
    description = []
    for line in help_text.splitlines():
        section = _GROUP.match(line)
        option = _FLAGS.match(line)
        if section or option:
            if flags:
                yield flags, args, '\n'.join(description).strip(), group
                flags = []
            if section:
                group = section[1]
            else:
                flags = [flag.strip() for flag in option[1].split(',')]
                columns = re.split(r' {2,}|\t+', line[option.end():], maxsplit=1)
                args = _PLACEHOLDER.findall(columns[0])
                description = columns[1:]
        elif flags and (not line or line[0].isspace()):
            description.append(line.strip())
    if flags:
        yield flags, args, '\n'.join(description).strip(), group


def parse_help(help_text):
    """Read the option spellings, argument hints and native defaults from --help."""
    options = []
    by_flag = {}
    for flags, args, description, group in _help_rows(help_text):
        if _COMMANDS.intersection(flags) or description.lower().startswith('the argument has been removed'):
            continue
        duplicate = next((by_flag[flag] for flag in flags if flag in by_flag), None)
        if duplicate is not None:
            for flag in flags:
                if flag not in by_flag:
                    duplicate['flags'].append(flag)
                    by_flag[flag] = duplicate
            continue
        long_flags = [flag for flag in flags if flag.startswith('--')]
        key = next((flag for flag in long_flags if not flag.startswith('--no-')),
                   (long_flags or flags)[0])
        if _ALIASES.get(key) in flags:
            key = _ALIASES[key]
        option = dict(key=key, flags=flags, arguments=args, description=description,
                      group=group, default=_documented_default(description))
        if key in _PICKERS:
            option['picker'] = _PICKERS[key]
        if key in _SECRET:
            option['secret'] = True
        if key in _REPEATABLE:
            option['repeatable'] = True
        options.append(option)
        by_flag.update(dict.fromkeys(flags, option))
    return options


_catalog_lock = Lock()


@lru_cache(maxsize=8)
def _read_catalog(binary, identity):
    # --help parses llama.cpp's option environment before printing the defaults.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith('LLAMA_ARG_') and key not in {'HF_TOKEN', 'LLAMA_API_KEY'}}
    library_paths = [str(binary.parent)]
    if env.get('LD_LIBRARY_PATH'):
        library_paths.append(env['LD_LIBRARY_PATH'])
    env['LD_LIBRARY_PATH'] = os.pathsep.join(library_paths)
    try:
        result = subprocess.run([str(binary), '--help'], env=env, capture_output=True,
                                encoding='utf-8', errors='replace', check=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError('Could not read llama-server --help') from error
    options = parse_help(result.stdout)
    if not options:
        raise RuntimeError('No server options were found in llama-server --help')
    return options


def catalog(version: Path | None):
    """Describe the installed server, refreshing when the selected binary changes."""
    if version is None:
        return []
    binary = version.resolve() / 'llama-server'
    try:
        info = binary.stat()
    except FileNotFoundError:
        return []
    except OSError as error:
        raise RuntimeError('Could not inspect the installed llama-server') from error
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError('The installed llama-server is not a regular file')
    identity = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
    with _catalog_lock:
        return deepcopy(_read_catalog(binary, identity))


def validate_overrides(overrides, options):
    """Copy canonical override rows after checking declared flag and argv arity."""
    if not isinstance(overrides, dict):
        raise ValueError('llama-server overrides must be a JSON object')
    by_key = {option['key']: option for option in options}
    clean = {}
    for key, occurrences in overrides.items():
        option = by_key.get(key)
        if option is None:
            raise ValueError('Unknown llama-server option')
        if not isinstance(occurrences, list):
            raise ValueError(f'{key} must contain a list of occurrences')
        arity = len(option['arguments'])
        rows = []
        for row in occurrences:
            if not isinstance(row, list) or len(row) != arity + 1 or row[0] not in option['flags']:
                raise ValueError(f'{key} must use one of its flags followed by {arity} argument(s)')
            # llama.cpp consumes each declared value position before reading another flag.
            for arg in row[1:]:
                if not isinstance(arg, str) or '\0' in arg:
                    raise ValueError(f'{key} arguments must be text without NUL characters')
                try:
                    arg.encode('utf-8')
                except UnicodeEncodeError as error:
                    raise ValueError(f'{key} arguments must be valid Unicode') from error
            rows.append(row.copy())
        clean[key] = rows
    return clean


def arguments(overrides):
    """Flatten validated overrides in insertion order for subprocess argv."""
    return [part for rows in overrides.values() for row in rows for part in row]


def value(overrides, key, default=None):
    """Return the last explicit first argument or the selected switch polarity."""
    occurrences = overrides.get(key)
    if not occurrences:
        return default
    flag, *args = occurrences[-1]
    if args:
        return args[0]
    if flag == key:
        return True
    return not (flag.startswith('--no-') or flag in _NEGATIVE_SHORT)
