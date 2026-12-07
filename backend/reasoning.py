"""Official llama.cpp reasoning effort / thinking budget controls."""
import json
import hashlib
import re
import pathlib
import struct
import threading
import urllib.request
from functools import lru_cache
from . import llama_client

BUDGETS={'low':512,'medium':2048,'high':8192,'max':32768}
NATIVE=('minimal','low','medium','high','xhigh','max')
_cache={}
_lock=threading.RLock()
_MARKERS=('enable_thinking','<think>','<|think|>','reasoning_content','reasoning_effort','reasoning_strength','<|channel|>thought','<|channel>thought','<start_of_turn>thought')

def file_identity(value):
    if not value:return None
    try:
        p=pathlib.Path(value)
        st=p.stat()
        return (str(p),st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)
    except OSError:return None

@lru_cache(maxsize=16)
def gguf_metadata(identity):
    # Read the GGUF metadata only, never tensor data or load model weights.
    if identity is None:return {}
    sizes={0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}
    limit=min(identity[3],256*1024*1024)
    result={}
    try:
        with open(identity[0],'rb') as f:
            def read(n):
                if n<0 or f.tell()+n>limit:raise ValueError('Invalid metadata size')
                b=f.read(n)
                if len(b)!=n:raise ValueError('Truncated GGUF')
                return b
            def u32():return struct.unpack('<I',read(4))[0]
            def u64():return struct.unpack('<Q',read(8))[0]
            def skip(n):
                if n<0 or f.tell()+n>limit:raise ValueError('Invalid metadata size')
                f.seek(n,1)
            def string(keep=False):
                n=u64()
                if keep:
                    if n>4*1024*1024:raise ValueError('Oversized metadata string')
                    return read(n).decode('utf-8','replace')
                skip(n)
            def value(t,keep=False):
                if t==8:return string(keep)
                if t==9:
                    item=u32();n=u64()
                    if n>8_000_000 or item==9:raise ValueError('Invalid metadata array')
                    if item in sizes:skip(n*sizes[item])
                    elif item==8:
                        for _ in range(n):string()
                    else:raise ValueError('Unknown metadata array type')
                    return None
                if t not in sizes:raise ValueError('Unknown metadata type')
                if keep and t==7:return bool(read(1)[0])
                skip(sizes[t])
            if read(4)!=b'GGUF' or u32() not in (2,3):return {}
            u64();count=u64()
            if count>100_000:return {}
            for _ in range(count):
                key=string(True)
                keep=key.startswith('tokenizer.chat_template') or key in ('clip.has_vision_encoder','clip.has_audio_encoder')
                t=u32()
                v=value(t,keep)
                if keep and v is not None:result[key]=v
    except (OSError,ValueError,struct.error):
        return {}
    return result

def template_support(template):
    return isinstance(template,str) and any(x in template for x in _MARKERS)

def template_efforts(template):
    if not isinstance(template,str) or 'reasoning_effort' not in template:return []
    # Some templates reject values outside a literal tuple/list instead of
    # dispatching through an effort map.
    guard=re.search(r"""\{%[-+]?\s*(?:if|elif)\b[^%]*?\breasoning_effort\s+not\s+in\s*
                     (?:\(([^()]*)\)|\[([^\[\]]*)\])\s*[-+]?%\}\s*
                     \{\{[-+]?\s*raise_exception\s*\(""",template,re.X)
    if guard:
        items=(guard[1] if guard[1] is not None else guard[2]).strip().removesuffix(',').split(',')
        values=[re.fullmatch(r"""(['"])([a-z]+)\1""",item.strip()) for item in items]
        if all(values):
            declared={value[2] for value in values}
            return [level for level in NATIVE if level in declared]
    match=re.search(r"\bset\s+effort_map\s*=\s*\{([^{}]+)\}",template)
    if not match:return []
    entries=dict(re.findall(r"""['"]([a-z]+)['"]\s*:\s*([0-9.]+)""",match[1]))
    return [level for level in NATIVE
            if level in entries and not (level=='xhigh' and entries.get('max')==entries[level])]

def metadata_caps(key):
    model,projector=key
    meta=gguf_metadata(model)
    templates=[v for k,v in meta.items() if k.startswith('tokenizer.chat_template')]
    supported=True if any(template_support(t) for t in templates) else None
    levels=next((levels for template in templates if (levels:=template_efforts(template))),[])
    media=gguf_metadata(projector)
    return {'native':levels,'supported':supported,
            'vision':media.get('clip.has_vision_encoder') if projector else False,
            'audio':media.get('clip.has_audio_encoder') if projector else False,
            'source':'metadata' if model and meta else 'unknown'}

def revision(config):
    return hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()

def capabilities(config,port,process=None,*,refresh=False):
    key=(file_identity(config['model']),file_identity(config.get('mmproj','')))
    with _lock:
        previous=_cache.get(key)
        result=dict(previous[1]) if previous else metadata_caps(key)
        if process is not None and process.poll() is None and (refresh or previous is None or previous[0]!=process.pid):
            try:
                with llama_client.endpoint(port).open('/props',timeout=2) as r:
                    props=json.load(r)
                caps=props.get('chat_template_caps') or {}
                template=props.get('chat_template_tool_use') or props.get('chat_template')
                reported=caps.get('reasoning_effort_levels') or []
                declared=template_efforts(template) if template else (metadata_caps(key)['native'] if not reported else [])
                rejected=caps.get('reasoning_effort_rejected') or []
                levels=[level for level in NATIVE if level not in rejected and (level in reported or level in declared)]
                supported=props.get('supports_thinking',caps.get('supports_thinking'))
                if supported is None:
                    supported=props.get('has_reasoning',caps.get('supports_reasoning'))
                if supported is None:
                    template=props.get('chat_template')
                    supported=True if levels or template_support(template) else (False if isinstance(template,str) and template else result['supported'])
                modalities=props.get('modalities') or {}
                result={'native':levels,'supported':True if levels else supported,
                        'vision':modalities.get('vision',result['vision']),
                        'audio':modalities.get('audio',result['audio']),
                        'source':'runtime'}
                if key not in _cache and len(_cache)>=16:_cache.pop(next(iter(_cache)))
                _cache[key]=(process.pid,dict(result))
            except (OSError,ValueError,TypeError,AttributeError):
                pass
        result['revision']=revision(config)
        result['model']=config['model']+'\n'+config.get('mmproj','')
        result['unlimited_default']=bool(config['thinking'] and config['reasoning_budget']==-1 and not result['native'])
        return result

def apply(payload,choice,caps,config):
    if choice is None:return
    if not isinstance(choice,str) or choice not in ('default','off',*NATIVE):
        raise ValueError('Invalid reasoning level.')
    if choice=='default' or caps['supported'] is False:return
    kwargs=payload.setdefault('chat_template_kwargs',{})
    if choice=='off':
        kwargs['enable_thinking']=False
        payload['reasoning_effort']='none'
        payload['thinking_budget_tokens']=0
        return
    if caps['native']:
        if choice not in caps['native']:return
        kwargs['enable_thinking']=True
        payload['reasoning_effort']=choice
        # /apply-template must also receive the selected level for accurate counting.
        kwargs['reasoning_effort']=choice
        kwargs['reasoning_strength']=choice
    elif choice in BUDGETS:
        kwargs['enable_thinking']=True
        payload['thinking_budget_tokens']=BUDGETS[choice]
