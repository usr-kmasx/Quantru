"""Validated, persistent settings for Quantru's llama.cpp engine."""
import json
import pathlib
import tempfile

if __package__:
    from . import llama_options, llama_profiles, model_catalog
else:
    import llama_options
    import llama_profiles
    import model_catalog

ROOT = pathlib.Path(__file__).resolve().parent
MODELS = ROOT / 'models'
FILE = ROOT / 'settings.json'
DEFAULTS = {
    'model': '',
    'mmproj': '',
    'models_directory': '', 'catalog_model': '',
    'context': 8192, 'thinking': True, 'max_tokens': -1,
    'gpu_mode': 'vram-first', 'gpu_margin': 768, 'flash_attention': 'on',
    'cache_k': 'q4_0', 'cache_v': 'q4_0', 'cache_prompt': True,
    'mmproj_offload': True, 'batch': 2048, 'ubatch': 512,
    'threads': 6, 'threads_batch': 6, 'reasoning_budget': -1,
    'temperature': 1.0, 'top_k': 64, 'top_p': .95, 'min_p': .05,
    'repeat_penalty': 1.0, 'presence_penalty': 0.0, 'frequency_penalty': 0.0,
    'seed': -1, 'auto_update': True,
    'spec_method': 'none', 'draft_model': '', 'draft_tokens': 3, 'draft_min': 0,
}
RUNTIME = {'models_directory','thinking','max_tokens','temperature','top_k','top_p','min_p',
           'repeat_penalty','presence_penalty','frequency_penalty','seed','auto_update'}
INTS = {'draft_tokens':(1,128),'draft_min':(0,128),'context':(512,262144),'max_tokens':(-1,262144),'gpu_margin':(128,4096),
        'batch':(32,8192),'ubatch':(32,8192),'threads':(1,64),'threads_batch':(1,64),
        'reasoning_budget':(-1,262144),'top_k':(0,262144),'seed':(-1,4294967295)}
FLOATS = {'temperature':(0,5),'top_p':(0,1),'min_p':(0,1),'repeat_penalty':(.1,3),
          'presence_penalty':(-2,2),'frequency_penalty':(-2,2)}
SPEC_METHODS = ('none','draft-mtp','draft-simple','draft-eagle3','draft-dflash','draft-dflash2','draft-dspark','draft-lilicorr')
CHOICES = {'spec_method':SPEC_METHODS,'gpu_mode':('vram-first','auto'),'flash_attention':('on','auto','off'),
           'cache_k':('f16','q8_0','q4_0','q4_1','q5_0','q5_1'),
           'cache_v':('f16','q8_0','q4_0','q4_1','q5_0','q5_1')}

def validate_advanced(advanced):
    required={'enabled','overrides'}
    if not isinstance(advanced,dict) or not required <= advanced.keys() <= (required|{'profile_id'}):
        raise ValueError('Invalid advanced profile')
    if type(advanced['enabled']) is not bool or not isinstance(advanced['overrides'],dict):
        raise ValueError('Invalid advanced profile')
    if 'profile_id' in advanced and not llama_profiles.valid_id(advanced['profile_id']):
        raise ValueError('Invalid saved profile ID')
    for rows in advanced['overrides'].values():
        if not isinstance(rows,list):raise ValueError('Invalid advanced option occurrences')
        for row in rows:
            if not isinstance(row,list) or not row or not all(isinstance(arg,str) for arg in row):
                raise ValueError('Invalid advanced option arguments')

def validate(data,check_files=True):
    if not isinstance(data,dict) or set(data) - (set(DEFAULTS)|{'advanced'}):
        raise ValueError('Unknown setting')
    advanced = data.get('advanced', {'enabled':False,'overrides':{}})
    validate_advanced(advanced)
    result = {**DEFAULTS, **data, 'advanced':advanced}
    check_files=check_files and not advanced['enabled'] and not result['catalog_model']
    for key,value in result.items():
        if key in INTS:
            lo,hi=INTS[key]
            if type(value) is not int or not lo <= value <= hi: raise ValueError(f'Invalid {key}')
        elif key in FLOATS:
            lo,hi=FLOATS[key]
            if type(value) not in (int,float) or not lo <= value <= hi: raise ValueError(f'Invalid {key}')
        elif key in CHOICES:
            if value not in CHOICES[key]: raise ValueError(f'Invalid {key}')
        elif type(DEFAULTS.get(key)) is bool:
            if type(value) is not bool: raise ValueError(f'Invalid {key}')
        elif key in ('model','mmproj','draft_model'):
            if value == '': continue
            if not isinstance(value,str): raise ValueError(f'Invalid {key}')
            path=pathlib.Path(value).expanduser().resolve()
            if not pathlib.Path(value).expanduser().is_absolute() or path.suffix.lower() != '.gguf' or (check_files and not path.is_file()):
                raise ValueError(f'{key}: choose an existing local GGUF')
            result[key]=str(path)
        elif key=='models_directory':
            if not isinstance(value,str) or '\0' in value or len(value)>4096:
                raise ValueError('Invalid models folder.')
            if value:
                path=pathlib.Path(value).expanduser()
                if not path.is_absolute():raise ValueError('Choose an absolute path for the models folder.')
                result[key]=str(path)
        elif key=='catalog_model' and value!='':
            if not result['models_directory'] or not model_catalog.valid_id(value):
                raise ValueError('Choose a model from the configured folder.')
            if not model_catalog.within_depth(value):result[key]=''
    method = result['spec_method']
    if method not in ('none','draft-mtp') and not result['draft_model']:
        raise ValueError('This method requires a compatible draft GGUF.')
    if method != 'none' and result['draft_model'] == result['model']:
        raise ValueError('Choose a separate draft model, or leave the path empty for integrated MTP.')
    if result['draft_min'] > result['draft_tokens']:
        raise ValueError('Minimum draft tokens cannot exceed maximum.')
    if result['ubatch'] > result['batch']: raise ValueError('Micro batch cannot exceed batch size')
    if result['max_tokens'] == 0: raise ValueError('Maximum tokens must be -1 or positive')
    if result['flash_attention']=='off' and result['cache_v']!='f16':
        raise ValueError('Quantized V cache requires Flash Attention')
    return result
def load():
    if not FILE.exists(): return validate(DEFAULTS)
    # A moved or temporarily unavailable model must not prevent the UI from opening.
    # Saving settings and starting inference still require real, existing files.
    return validate(json.loads(FILE.read_text()),check_files=False)

def advanced_enabled(config):
    return config.get('advanced',{}).get('enabled',False)

def advanced_overrides(config):
    advanced=config['advanced']
    overrides=advanced['overrides']
    if 'profile_id' in advanced:return llama_profiles.available_overrides(overrides,ROOT)
    return overrides

def profile_candidate(current, updates):
    if not isinstance(updates,dict) or set(updates) - ((set(DEFAULTS)|{'advanced'})-{'catalog_model'}):
        raise ValueError('Unknown setting')
    advance=updates.get('advanced',{'enabled':False,'overrides':{}})
    validate_advanced(advance)
    common={}
    if 'models_directory' in updates:
        folder=updates['models_directory']
        if not isinstance(folder,str) or '\0' in folder or len(folder)>4096:
            raise ValueError('Invalid models folder.')
        folder=str(pathlib.Path(folder).expanduser()) if folder else ''
        if folder!=current.get('models_directory',''):
            if folder and not pathlib.Path(folder).is_dir():raise ValueError('Choose an existing models folder.')
            common={'models_directory':folder,'catalog_model':''}
    if advance['enabled']:
        return validate({**current,**common,'advanced':advance})
    ordinary={k:v for k,v in updates.items() if k not in ('advanced','models_directory')}
    saved_advanced={'overrides':{},**current.get('advanced',{}),'enabled':False}
    changes_profile=any(current.get(key)!=value for key,value in ordinary.items()) or advanced_enabled(current)
    return validate({**current,**ordinary,**common,'advanced':saved_advanced},check_files=changes_profile or not common)

def catalog_candidate(current,model_id):
    if model_id!='':model_catalog.select(current.get('models_directory',''),model_id)
    return validate({**current,'catalog_model':model_id},check_files=False)

def with_catalog_model(config):
    """Resolve the selected GGUF only in the launch settings, keeping both profiles intact."""
    model_id=config.get('catalog_model')
    if not model_id:return config
    model=model_catalog.select(config['models_directory'],model_id)
    path=str(model.path)
    projector=str(model.projector or '')
    result={**config,'catalog_model':''}
    if not advanced_enabled(config):
        if config['model']!=str(model.path.resolve()):
            result.update(mmproj=projector,draft_model='',spec_method='none')
        elif not config['mmproj'] and projector:
            result['mmproj']=projector
        return {**result,'model':path}

    overrides=advanced_overrides(config).copy()
    configured=llama_options.value(overrides,'--model')
    same_model=bool(configured and (ROOT/configured).resolve()==model.path.resolve())
    overrides={key:rows for key,rows in overrides.items() if not llama_profiles.is_model_source(key)}
    overrides['--model']=[['--model',path]]
    if not same_model:
        for key in ('--shard','--mmproj','--mmproj-url','--spec-draft-model','--spec-draft-hf'):
            overrides.pop(key,None)
        methods=[]
        for flag,value in overrides.pop('--spec-type',[]):
            retained=[method for method in value.split(',') if not method.startswith('draft-')]
            if retained:methods.append([flag,','.join(retained)])
        if methods:overrides['--spec-type']=methods
    if projector and '--mmproj' not in overrides and '--mmproj-url' not in overrides and llama_options.value(overrides,'--mmproj-auto') is not False:
        overrides['--mmproj']=[['--mmproj',projector]]
    return {**result,'advanced':{**config['advanced'],'overrides':overrides}}

def configured(data):
    if data.get('catalog_model'):return True
    if not advanced_enabled(data):return bool(data['model'])
    return llama_profiles.model_configured(advanced_overrides(data))

def missing_paths(data):
    if data.get('catalog_model'):
        return [] if model_catalog.available(data['models_directory'],data['catalog_model']) else ['catalog_model']
    if advanced_enabled(data):
        options=advanced_overrides(data)
        missing=[]
        for flag in ('--model','--mmproj','--spec-draft-model'):
            rows=options.get(flag)
            if rows and len(rows[-1])==2 and rows[-1][1] and not (ROOT/rows[-1][1]).is_file():
                missing.append(flag)
        return missing
    return [key for key in ('model','mmproj','draft_model')
            if data.get(key) and not pathlib.Path(data[key]).is_file()]

def save(data,*,check_files=True):
    data=validate(data,check_files=check_files)
    with tempfile.NamedTemporaryFile(mode='w',dir=ROOT,delete=False) as f:
        tmp=pathlib.Path(f.name); json.dump(data,f,indent=2); f.write('\n')
    tmp.replace(FILE)
    return data
