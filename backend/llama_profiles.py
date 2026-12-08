"""Local saved llama.cpp settings and their available model files."""
import json
from pathlib import Path
import re
import tempfile
import threading
from urllib.parse import unquote, urlsplit
import uuid

if __package__:
    from . import llama_options
else:
    import llama_options


_MODEL_SOURCES = ('--model', '--model-url', '--hf-repo', '--docker-repo', '--models-dir', '--models-preset')
_ID = re.compile(r'[a-f0-9]{32}')
_SPLIT_GGUF = re.compile(r'(.+)-(\d{5})-of-(\d{5})(\.gguf)', re.IGNORECASE)
_ASSET_FLAGS = ('--lora', '--lora-scaled', '--control-vector', '--control-vector-scaled')
_LOCK = threading.Lock()


def valid_id(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def is_model_source(key):
    return (key in _MODEL_SOURCES or key == '--spec-default' or
            (key.startswith(('--fim-', '--embd-', '--gpt-oss-', '--vision-')) and key.endswith(('-default', '-spec'))))


def model_configured(overrides):
    for key, rows in overrides.items():
        if rows and is_model_source(key):
            value = llama_options.value(overrides, key)
            if value:
                return True
    return False


def _base_name(overrides):
    for flag in _MODEL_SOURCES:
        value = llama_options.value(overrides, flag)
        if not isinstance(value, str) or not value.strip():
            continue
        if flag == '--model-url':
            try:
                value = unquote(urlsplit(value).path)
            except ValueError:
                continue
        elif flag in ('--hf-repo', '--docker-repo'):
            value = value.rsplit('/', 1)[-1].split(':', 1)[0]
        name = Path(value).name
        if name.lower().endswith('.gguf'):
            name = name[:-5]
        if name.strip():
            return name.strip()[:120]
    return 'Profile'


def _read(directory):
    path = directory / 'llama_profiles.json'
    try:
        profiles = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    if not isinstance(profiles, list) or any(
        not isinstance(p, dict) or not valid_id(p.get('id')) or not isinstance(p.get('name'), str)
        or not isinstance(p.get('overrides'), dict)
        for p in profiles
    ):
        raise ValueError('Saved llama.cpp profiles are unreadable.')
    return profiles


def _write(directory, profiles):
    with tempfile.NamedTemporaryFile(mode='w', dir=directory, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(profiles, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            temporary.replace(directory / 'llama_profiles.json')
        finally:
            temporary.unlink(missing_ok=True)


def _summaries(profiles):
    return [{'id': p['id'], 'name': p['name']} for p in profiles]


def summaries(directory):
    with _LOCK:
        return _summaries(_read(directory))


def manage(directory, action, *, profile_id=None, name=None, overrides=None):
    if action not in ('create', 'load', 'rename', 'delete'):
        raise ValueError('Unknown profile operation.')
    with _LOCK:
        profiles = _read(directory)
        if action == 'create':
            base = _base_name(overrides)
            existing = {p['name'].casefold() for p in profiles}
            unique = base
            number = 2
            while unique.casefold() in existing:
                suffix = f' ({number})'
                unique = base[:120-len(suffix)] + suffix
                number += 1
            profile = {'id': uuid.uuid4().hex, 'name': unique, 'overrides': overrides}
            profiles.append(profile)
        else:
            if not valid_id(profile_id):
                raise ValueError('Invalid profile ID.')
            profile = next((p for p in profiles if p['id'] == profile_id), None)
            if profile is None:
                raise ValueError('Profile not found.')
            if action == 'rename':
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
                    raise ValueError('Enter a profile name of up to 120 characters.')
                name = name.strip()
                if any(p is not profile and p['name'].casefold() == name.casefold() for p in profiles):
                    raise ValueError('A profile with this name already exists.')
                profile['name'] = name
            elif action == 'delete':
                profiles.remove(profile)
                profile = None
        if action != 'load':
            _write(directory, profiles)
        result = {'profiles': _summaries(profiles)}
        if profile is not None:
            result['profile'] = profile
        return result


def _model_file_exists(root, value):
    if not value:
        return True
    path = root / value
    try:
        if not path.is_file():
            return False
        split = _SPLIT_GGUF.fullmatch(path.name)
        if split is None:
            return True
        prefix, _, count, extension = split.groups()
        return all(path.with_name(f'{prefix}-{part:05d}-of-{count}{extension}').is_file()
                   for part in range(1, int(count) + 1))
    except OSError:
        return False


def _filter_values(rows, available):
    filtered = []
    for flag, values in rows:
        retained = [value for value in values.split(',') if available(value)]
        if retained:
            filtered.append([flag, ','.join(retained)])
    return filtered


def available_overrides(overrides, root):
    """Omit absent model assets from the launch snapshot, preserving saved paths."""
    usable = dict(overrides)
    main = llama_options.value(overrides, '--model')
    shards = overrides.get('--shard', [])
    available_shards = _filter_values(shards, lambda shard: _model_file_exists(root, shard))
    if not _model_file_exists(root, main) or shards != available_shards:
        # An incomplete model cannot be opened. Keep it on standby rather than
        # autoloading a different model through another source in the profile.
        usable = {key: rows for key, rows in usable.items() if not is_model_source(key) and key != '--shard'}

    if not _model_file_exists(root, llama_options.value(overrides, '--mmproj')):
        usable.pop('--mmproj', None)
    if not _model_file_exists(root, llama_options.value(overrides, '--spec-draft-model')):
        usable.pop('--spec-draft-model', None)
        usable.pop('--spec-draft-hf', None)
        methods = _filter_values(overrides.get('--spec-type', []), lambda method: not method.startswith('draft-'))
        if methods:
            usable['--spec-type'] = methods
        else:
            usable.pop('--spec-type', None)
    for key in _ASSET_FLAGS:
        if key not in overrides:
            continue
        def exists(value):
            path = value.rsplit(':', 1)[0] if key.endswith('-scaled') else value
            return _model_file_exists(root, path)

        rows = _filter_values(overrides[key], exists)
        if rows:
            usable[key] = rows
        else:
            usable.pop(key)
    return usable
