"""Build the composer catalog from local GGUF files and their sidecars."""
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
from threading import Lock, Thread

if __package__:
    from . import image_settings
    from .gguf import file_identity, read_metadata
    from .llama_profiles import SPLIT_GGUF, model_file_exists
else:
    import image_settings
    from gguf import file_identity, read_metadata
    from llama_profiles import SPLIT_GGUF, model_file_exists


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    path: Path
    projector: Path | None


def valid_id(value):
    if not isinstance(value,str) or not value or len(value)>4096 or '\0' in value:
        return False
    path=Path(value)
    return (not path.is_absolute() and '..' not in path.parts and path.as_posix()==value
            and path.suffix.lower()=='.gguf')


def within_depth(model_id):
    return len(Path(model_id).parts)<=2


@lru_cache(maxsize=128)
def _language_model(identity):
    fields={'general.architecture','general.type','tokenizer.ggml.model'}
    metadata=read_metadata(identity,lambda key:key in fields or key.endswith('.pooling_type'))
    architecture=metadata.get('general.architecture','')
    tokenizer=metadata.get('tokenizer.ggml.model','')
    if not isinstance(architecture,str) or not architecture or not isinstance(tokenizer,str):return False
    if not tokenizer or tokenizer.casefold() in ('none','no_vocab'):return False
    if metadata.get('general.type','model')!='model':return False
    architecture=architecture.casefold()
    if ('bert' in architecture or architecture.startswith(('clip','flux','qwen_image','qwen-image',
            'z_image','z-image','stable-diffusion','stable_diffusion','sdxl'))):return False
    return metadata.get(architecture+'.pooling_type',0) in (-1,0)


def _primary(path,excluded):
    name=path.stem.casefold()
    if 'mmproj' in name or name.startswith(('mtp-','dspark-','dflash-','eagle3-')):return False
    split=SPLIT_GGUF.fullmatch(path.name)
    if split and (split[2]!='00001' or int(split[3])<2):return False
    return path.resolve() not in excluded and _language_model(file_identity(path))


def _files(root,directory,names):
    result=[]
    for name in sorted(names,key=str.casefold):
        path=directory/name
        if path.suffix.lower()!='.gguf':continue
        try:
            if path.is_file() and path.resolve().is_relative_to(root):result.append(path)
        except (OSError,RuntimeError):continue
    return result


def _models(root,directory,names,excluded):
    projectors=[]
    primaries=[]
    for path in _files(root,directory,names):
        name=path.stem
        lower=name.casefold()
        if 'mmproj' in lower:
            projectors.append(path)
            continue
        if not _primary(path,excluded):continue
        split=SPLIT_GGUF.fullmatch(path.name)
        if split:
            name=split[1]
            if not model_file_exists(root,path):continue
        primaries.append((path,name))

    for path,name in primaries:
        exact=[file for file in projectors if file.stem.casefold() in
               {f'mmproj-{name}'.casefold(),f'{name}-mmproj'.casefold()}]
        projector=(exact[0] if len(exact)==1 else projectors[0]
                   if directory!=root and len(primaries)==len(projectors)==1 else None)
        yield Model(path.relative_to(root).as_posix(),name,path,projector)


_scan_lock=Lock()


def scan(directory):
    if not directory:return []
    root=Path(directory).resolve()
    if not root.is_dir():raise ValueError('The models folder is unavailable.')
    result=[]
    excluded=image_settings.configured_assets()
    with _scan_lock:
        for parent,subfolders,files in os.walk(root):
            folder=Path(parent)
            if folder!=root:subfolders.clear()
            result.extend(_models(root,folder,files,excluded))
    return sorted(result,key=lambda model:(model.name.casefold(),model.id.casefold()))


def preload(directory):
    if not directory:return

    def warm():
        try:scan(directory)
        except (ValueError,OSError,RuntimeError):pass

    Thread(target=warm,name='model-catalog',daemon=True).start()


def available(directory,model_id):
    if not directory or not valid_id(model_id) or not within_depth(model_id):return False
    try:
        root=Path(directory).resolve()
        path=root/model_id
        return (path.resolve().is_relative_to(root) and model_file_exists(root,path)
                and _primary(path,image_settings.configured_assets()))
    except (OSError,RuntimeError):return False


def select(directory,model_id):
    if not available(directory,model_id):raise ValueError('The selected GGUF or one of its parts is unavailable.')
    root=Path(directory).resolve()
    path=root/model_id
    try:
        if path.parent.resolve().is_relative_to(root):
            excluded=image_settings.configured_assets()
            model=next((item for item in _models(root,path.parent,os.listdir(path.parent),excluded) if item.id==model_id),None)
            if model is not None:return model
    except (OSError,RuntimeError):pass
    raise ValueError('The selected GGUF or one of its parts is unavailable.')
