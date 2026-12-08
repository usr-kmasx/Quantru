(() => {
  const cache = ['f16','q8_0','q4_0','q4_1','q5_0','q5_1'];
  const llamaGroups = [
    ['General', [
      ['model','Model','text','Absolute path to a local GGUF model.'],
      ['mmproj','Multimodal projector','text','Optional GGUF projector. Leave empty for text only.'],
      ['context','Context length','number','Total context in tokens.',512,262144,1],
      ['thinking','Thinking','bool','Enable model reasoning when supported.'],
      ['max_tokens','Maximum output tokens','number','-1 = no explicit limit.',-1,262144,1],
      ['temperature','Temperature','number','Lower values make outputs more deterministic.',0,5,.05],
    ]],
    ['Speculative Decoding', [
      ['spec_method','Method','select','Accelerate generation using compatible predictions.',[
        ['none','Disabled'],['draft-mtp','MTP'],['draft-simple','Draft model'],['draft-eagle3','EAGLE-3'],
        ['draft-dflash','DFlash'],['draft-dflash2','DFlash2'],['draft-dspark','DSpark'],['draft-lilicorr','LiliCorr']]],
      ['draft_model','Draft model','text','Compatible auxiliary GGUF. Leave empty for integrated MTP.'],
      ['draft_tokens','Maximum draft tokens','number','Tokens predicted per drafting step.',1,128,1],
      ['draft_min','Minimum draft tokens','number','Minimum accepted draft length. 0 = no minimum.',0,128,1],
    ]],
    ['GPU & memory', [
      ['gpu_mode','GPU allocation','select','Prefer VRAM, with automatic RAM fallback.',[['vram-first','VRAM first'],['auto','Automatic fit']]],
      ['flash_attention','Flash Attention','select','Optimized attention implementation.',['on','auto','off']],
      ['cache_k','K cache type','select','Key cache precision.',cache],
      ['cache_v','V cache type','select','Value cache precision.',cache],
      ['gpu_margin','Free VRAM margin','number','MiB reserved when using automatic fit.',128,4096,64],
      ['mmproj_offload','Projector GPU offload','bool','Run the multimodal projector on the GPU.'],
      ['cache_prompt','Prompt cache','bool','Reuse matching prompt tokens.'],
    ]],
    ['Sampling', [
      ['top_k','Top K','number','Maximum candidate tokens. 0 = disabled.',0,262144,1],
      ['top_p','Top P','number','Cumulative probability threshold.',0,1,.01],
      ['min_p','Min P','number','Minimum relative token probability.',0,1,.01],
      ['repeat_penalty','Repetition penalty','number','1 = disabled.',.1,3,.05],
      ['presence_penalty','Presence penalty','number','Penalize previously used tokens.',-2,2,.05],
      ['frequency_penalty','Frequency penalty','number','Penalize frequent tokens.',-2,2,.05],
      ['seed','Seed','number','-1 = random seed.',-1,4294967295,1],
      ['reasoning_budget','Thinking budget','number','-1 = unrestricted. 0 = no thinking tokens.',-1,262144,1],
    ]],
    ['Performance', [
      ['batch','Batch size','number','Logical maximum prompt batch.',32,8192,32],
      ['ubatch','Micro batch size','number','Physical batch size.',32,8192,32],
      ['threads','CPU threads','number','Threads during generation.',1,64,1],
      ['threads_batch','Batch threads','number','Threads during prompt processing.',1,64,1],
    ]],
    ['Backend', [
      ['auto_update','Check for updates on startup','bool','Checks official llama.cpp releases in the background.'],
    ]]
  ];
  const normalFlags = {
    model:['--model'],mmproj:['--mmproj'],context:['--ctx-size'],thinking:['--reasoning','--reasoning-format'],
    max_tokens:['--predict','--n-predict'],temperature:['--temp'],
    spec_method:['--spec-type'],draft_model:['--spec-draft-model'],draft_tokens:['--spec-draft-n-max'],draft_min:['--spec-draft-n-min'],
    gpu_mode:['--gpu-layers','--n-gpu-layers','--fit'],flash_attention:['--flash-attn'],
    cache_k:['--cache-type-k'],cache_v:['--cache-type-v'],gpu_margin:['--fit-target'],
    mmproj_offload:['--mmproj-offload','--no-mmproj-offload'],cache_prompt:['--cache-prompt','--no-cache-prompt'],
    top_k:['--top-k'],top_p:['--top-p'],min_p:['--min-p'],repeat_penalty:['--repeat-penalty'],
    presence_penalty:['--presence-penalty'],frequency_penalty:['--frequency-penalty'],seed:['--seed'],
    reasoning_budget:['--reasoning-budget'],batch:['--batch-size'],ubatch:['--ubatch-size'],
    threads:['--threads'],threads_batch:['--threads-batch'],
  };
  const advancedNames = new Map();
  for(const [,fields] of llamaGroups){
    for(const [key,label] of fields){
      for(const flag of normalFlags[key]||[])advancedNames.set(flag,label);
    }
  }
  const specializedNames = {
    '--fit':'Automatic model fit','--gpu-layers':'GPU layers','--n-gpu-layers':'GPU layers',
    '--reasoning-format':'Reasoning format','--chat-template':'Chat template',
    '--lora':'LoRA adapter','--lora-scaled':'Scaled LoRA adapter','--api-key':'API key',
  };
  const flagAcronyms = {api:'API',cpu:'CPU',gguf:'GGUF',gpu:'GPU',kv:'KV',lora:'LoRA',numa:'NUMA',rpc:'RPC',ssl:'SSL',url:'URL'};
  const advancedGroups = {'common params':'General','sampling params':'Sampling','example-specific params':'Server'};
  const negativeShortFlags = new Set(['-nkvo','-nr','-no-kvu','-nocb','-no-ag']);
  const imageGroups = [
    ['General', [
      ['diffusion','Diffusion model','text','Absolute path to the image generation model.'],
      ['encoder','Text encoder','text','Compatible language encoder model.'],
      ['llm_vision','LLM Vision (mmproj)','text','Optional projector for image editing. The installed Qwen Image 2.1 + Qwen3-VL pair uses its original mmproj automatically when empty.'],
      ['clip_vision','CLIP Vision','text','Optional compatible CLIP vision encoder for reference models that require it.'],
      ['vae','VAE','text','Compatible image encoder and decoder.'],
      ['resolution_presets','Resolution presets','presets','Quickly choose a common image size or restore the default.'],
      ['width','Width','number','Image width in pixels.',128,2048,16],
      ['height','Height','number','Image height in pixels.',128,2048,16],
    ]],
    ['LoRA', [
      ['loras','LoRA adapters','loras','Optional compatible LoRA files. Add an absolute path and set the strength.'],
      ['lora_apply_mode','Application mode','select','Auto selects the compatible mode for quantized weights.',[['auto','Auto'],['immediately','Immediately'],['at_runtime','At runtime']]],
    ]],
    ['Sampling', [
      ['steps','Steps','number','Number of denoising steps.',1,150,1],
      ['cfg','CFG scale','number','Classifier-free guidance scale.',0,30,.1],
      ['sampler','Sampler','select','Denoising sampling method.',['euler','euler_a','heun','dpm2','dpm++2s_a','dpm++2m','dpm++2mv2','ipndm','ipndm_v','lcm','ddim_trailing','tcd','res_multistep','res_2s','er_sde','euler_cfg_pp','euler_a_cfg_pp','euler_ge','dpm++2m_sde','dpm++2m_sde_bt','lms']],
      ['scheduler','Scheduler','select','Noise schedule.',['discrete','karras','exponential','ays','gits','sgm_uniform','simple','smoothstep','kl_optimal','lcm','bong_tangent','ltx2','logit_normal','flux2','flux','beta','llada_image']],
      ['seed','Seed','number','-1 = random seed.',-1,2147483647,1],
    ]],
    ['GPU & memory', [
      ['encoder_backend','Text encoder backend','select','Diffusion and VAE always use Vulkan.',[['cpu','CPU'],['vulkan0','Vulkan']]],
      ['weight_mode','Weight allocation','select','Keep weights in RAM or fit automatically.',[['offload','CPU offload'],['auto','Automatic fit']]],
      ['mmap','Memory mapping','bool','Map model weights from disk.'],
      ['vae_tiling','VAE tiling','bool','Decode image in tiles to reduce VRAM usage.'],
      ['vae_tile_size','VAE tile size','number','Tile width and height in pixels.',64,1024,16],
    ]],
    ['Performance', [
      ['threads','CPU threads','number','0 = automatic selection.',0,64,1],
      ['compatibility','Vulkan compatibility','bool','Limit and serialize submissions for older GPUs.'],
      ['auto_update','Check for updates on startup','bool','Downloads validated official Vulkan releases in the background.'],
    ]]
  ];
  function initialize(selector,formId,buttonId,endpoint,groups,isImage){
  const dialog=document.querySelector(selector);
  const form=dialog.querySelector(formId);
  const status=dialog.querySelector('.llama-settings-status');
  const apply=dialog.querySelector('.settings-apply');
  const reset=dialog.querySelector('.settings-reset');
  const normalPanel=isImage?form:form.querySelector('#llama-settings-normal-panel');
  const sharedPanel=form.querySelector('#llama-settings-shared-panel');
  const advancedPanel=form.querySelector('#llama-settings-advanced-panel');
  const advancedToggle=form.querySelector('#llama-settings-advanced');
  const profileAdd=dialog.querySelector('.settings-profile-add');
  const settingsBody=dialog.querySelector('.llama-settings-body');
  const savedProfiles=form.querySelector('.settings-saved-profiles');
  const savedProfilesList=form.querySelector('.settings-saved-profile-list');
  const profileSelect=form.querySelector('.settings-profile-select');
  const profileSelection=form.querySelector('#llama-profile-selection');
  const search=dialog.querySelector('#llama-settings-search');
  const searchToggle=dialog.querySelector('.settings-search-toggle');
  const searchClear=dialog.querySelector('.settings-search-clear');
  const searchEmpty=form.querySelector('.settings-search-empty');
  let info = null, controls = new Map(), applying = false;
  const advancedControls=new Map(), catalogByFlag=new Map();
  let loadedOverrides={};
  let draftProfileId=null, profileApplyRequested=false, profileBusy=false;
  let cancelProfileRename=null;
  let loraList=null, loraAdd=null, resolutionPresetButtons=[];
  let modelsFolder=null;
  const resolutionPresets=[
    ['Default · 512×512',512,512],
    ['Square · 768×768',768,768],
    ['4:3 · 1024×768',1024,768],
    ['16:9 · 1024×576',1024,576],
    ['3:4 · 768×1024',768,1024],
    ['9:16 · 576×1024',576,1024],
  ];
  function syncResolutionPresets(){
    const width=controls.get('width')?.valueAsNumber;
    const height=controls.get('height')?.valueAsNumber;
    for(const item of resolutionPresetButtons){
      const active=width===item.width&&height===item.height;
      item.button.classList.toggle('active',active);
      item.button.setAttribute('aria-pressed',String(active));
    }
  }
  function pathControl(field,kind){
    const wrap=make('div','settings-path-control');
    const browse=make('button','settings-browse');
    browse.type='button';
    browse.dataset.kind=kind;
    browse.title=kind==='directory'?'Browse folders':'Browse model files';
    browse.setAttribute('aria-label',browse.title);
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    const path=document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d','M3 7V5a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z');
    svg.append(path);browse.append(svg);
    wrap.append(field,browse);return wrap;
  }
  function addLora(entry={path:'',strength:1,enabled:true}){
    const row=make('div','lora-entry');
    const line=make('div','lora-entry-actions');
    const path=make('input','settings-control lora-path');path.type='text';path.placeholder='/path/to/adapter.safetensors';path.value=entry.path;path.required=true;path.spellcheck=false;path.setAttribute('aria-label','LoRA path');
    const enabled=make('input','settings-switch');enabled.type='checkbox';enabled.checked=entry.enabled;enabled.setAttribute('aria-label','Enable LoRA');
    const strength=make('input','settings-control');strength.type='number';strength.min=-10;strength.max=10;strength.step='any';strength.required=true;strength.value=entry.strength;strength.setAttribute('aria-label','LoRA strength');
    const remove=make('button','lora-remove','Remove');remove.type='button';remove.onclick=()=>{row.remove();changed();};
    const power=make('label','lora-strength');power.append(make('span','','Strength'),strength);
    line.append(enabled,power,remove);row.append(pathControl(path,'lora'),line);loraList.append(row);
    row.readValue=()=>({path:path.value.trim(),strength:strength.valueAsNumber,enabled:enabled.checked});
  }
  function make(tag,cls,text) {
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text!==undefined)n.textContent=text;
    return n;
  }
  function advancedName(key){
    const words=key.replace(/^-+/,'').split(/[-_]+/);
    return specializedNames[key]||advancedNames.get(key)||words.map((word,index)=>
      flagAcronyms[word]||(index===0?word.charAt(0).toUpperCase()+word.slice(1):word)).join(' ');
  }
  function optionControl(option,label,descriptionId,entries){
    const {key,flags,arguments:args}=option;
    if(!args.length){
      const field=make('select','settings-control settings-option-switch');
      field.setAttribute('aria-label',label);
      field.setAttribute('aria-describedby',descriptionId);
      const negative=flags.find(flag=>flag!==key&&flag.startsWith('--no-'))
        ||flags.find(flag=>flag!==key&&negativeShortFlags.has(flag));
      for(const value of ['',key,negative].filter(value=>value!==undefined)){
        const item=make('option','',value||'Default');item.value=value;field.append(item);
      }
      const saved=entries.at(-1)?.[0];
      const savedNegative=saved!==key&&(saved?.startsWith('--no-')||negativeShortFlags.has(saved));
      const initial=savedNegative&&negative?negative:flags.includes(saved)?key:'';
      field.value=initial;
      return {element:field, read:()=>field.value===initial?entries:field.value?[[field.value]]:[]};
    }
    const values=make('div','settings-option-values');
    const list=make('div','settings-option-entries');
    values.append(list);
    if(option.repeatable||entries.length>1){
      const add=make('button','settings-option-add','Add value');
      add.type='button';
      add.setAttribute('aria-label',`Add value for ${label}`);
      add.addEventListener('click',()=>{
        appendEntry([key],true);
        list.lastElementChild.querySelector('input,textarea').focus();
        changed();
      });
      for(const entry of entries)appendEntry(entry,true);
      values.append(add);
    }else{
      appendEntry(entries[0]||[key],false);
    }
    function appendEntry(entry,removable){
      const row=make('div','settings-option-entry');
      const custom=removable?null:make('input');
      const fields=[];
      if(custom){
        custom.type='checkbox';
        custom.checked=entry.length>1;
        const toggle=make('label','settings-option-override');
        custom.setAttribute('aria-label',`Override default for ${label}`);
        toggle.append(custom,make('span','','Override default'));
        row.append(toggle);
      }
      for(const [i,arg] of args.entries()){
        const path=i===0&&option.picker;
        const field=make(path||option.secret?'input':'textarea','settings-control settings-option-argument');
        if(path||option.secret)field.type=option.secret?'password':'text';
        else field.rows=1;
        field.spellcheck=false;field.autocomplete='off';field.value=entry[i+1]??'';
        field.placeholder=arg;
        field.setAttribute('aria-label',args.length===1?label:`${label} (${arg})`);
        field.setAttribute('aria-describedby',descriptionId);
        if(custom)field.addEventListener('input',()=>{custom.checked=true;});
        row.append(path==='gguf'?pathControl(field,path):field);
        fields.push(field);
      }
      if(removable){
        const remove=make('button','settings-option-remove','Remove');
        remove.type='button';
        remove.setAttribute('aria-label',`Remove value for ${label}`);
        remove.addEventListener('click',()=>{row.remove();changed();});
        row.append(remove);
      }
      row.readValue=()=>{
        if(custom&&!custom.checked)return null;
        const args=fields.map(field=>field.value);
        return args.every((value,i)=>value===entry[i+1])?entry:[key,...args];
      };
      list.append(row);
    }
    return {element:values, read:()=>Array.from(list.children,row=>row.readValue()).filter(Boolean)};
  }
  function buildAdvanced(overrides){
    advancedPanel.replaceChildren();
    advancedControls.clear();
    catalogByFlag.clear();
    const sections=new Map();
    for(const [i,option] of (info.advanced_options||[]).entries()){
      for(const flag of option.flags)catalogByFlag.set(flag,option);
      if(!sections.has(option.group)){
        const section=make('section','settings-category');
        const list=make('div','settings-list');
        section.append(make('h3','',advancedGroups[option.group]||option.group),list);
        sections.set(option.group,list);advancedPanel.append(section);
      }
      const label=advancedName(option.key);
      const row=make('div','settings-row settings-advanced-option');
      row.dataset.option=option.key;
      row.searchFlags=option.flags;
      row.searchText=searchText(`${label} ${option.description||''}`);
      const text=make('div','settings-label');
      const description=make('div','settings-option-description');
      description.id=`llama-option-description-${i}`;
      description.append(make('code','settings-option-flags',option.flags.join(', ')));
      if(option.description)description.append(make('p','settings-description',option.description));
      if(option.default!==null&&option.default!==undefined&&!/\bdefaults?\b/i.test(option.description||'')){
        description.append(make('p','settings-description',`Default · ${option.default||'(empty)'}`));
      }
      text.append(make('span','settings-name',label),description);
      const editor=optionControl(option,label,description.id,overrides[option.key]||[]);
      advancedControls.set(option.key,editor.read);
      row.append(text,editor.element);
      const list=sections.get(option.group);
      if(option.key==='--model'||option.key==='--mmproj')list.prepend(row);
      else list.append(row);
    }
    for(const [key,field] of controls){
      const flags=new Set(normalFlags[key]||[]);
      for(const flag of [...flags]){
        for(const alias of catalogByFlag.get(flag)?.flags||[])flags.add(alias);
      }
      field.closest('.settings-row').searchFlags=[...flags];
    }
    loadedOverrides=overrides;
  }
  function renderSavedProfiles(){
    cancelProfileRename=null;
    savedProfilesList.replaceChildren();
    const profiles=info.saved_profiles||[];
    const selected=profiles.find(profile=>profile.id===draftProfileId);
    profileSelect.disabled=!profiles.length||!!info.saved_profiles_error;
    profileSelection.textContent=info.saved_profiles_error?'Saved profiles unavailable':
      selected?.name||(profiles.length?'Select a profile':'No saved profiles');
    profileSelect.title=info.saved_profiles_error||selected?.name||'';
    if(profileSelect.disabled){setProfilesOpen(false);return;}
    for(const {id,name} of profiles){
      const row=make('div','settings-saved-profile-row');
      for(const [action,label,css] of [
        ['load','Load','settings-profile-choice'],
        ['rename','Rename','settings-profile-action'],
        ['delete','Delete','settings-profile-action'],
      ]){
        const button=make('button',css,action==='load'?name:label);
        button.type='button';
        button.dataset.profileId=id;
        button.dataset.profileAction=action;
        button.setAttribute('aria-label',`${label} ${name}`);
        if(action==='load'){
          button.title=name;
          button.setAttribute('aria-pressed',String(draftProfileId===id));
        }
        button.addEventListener('click',()=>editSavedProfile(action,id,name,button));
        row.append(button);
      }
      savedProfilesList.append(row);
    }
  }
  function setProfilesOpen(open){
    savedProfilesList.hidden=!open;
    profileSelect.setAttribute('aria-expanded',String(open));
    if(!open)cancelProfileRename?.();
    if(open){
      fitProfileList();
      const profile=savedProfilesList.querySelector('[aria-pressed="true"]')||savedProfilesList.querySelector('.settings-profile-choice');
      if(profile){
        profile.focus({preventScroll:true});
        savedProfilesList.scrollTop=Math.max(0,profile.offsetTop+profile.offsetHeight-savedProfilesList.clientHeight);
      }
    }
  }
  function fitProfileList(){
    if(savedProfilesList.hidden)return;
    const anchor=savedProfiles.getBoundingClientRect();
    const available=anchor.top-dialog.getBoundingClientRect().top-12;
    const style=savedProfilesList.style;
    style.left=`${anchor.left}px`;
    style.width=`${anchor.width}px`;
    style.bottom=`${window.innerHeight-anchor.top+6}px`;
    style.setProperty('--profile-menu-room',`${Math.max(0,available)}px`);
  }
  function editSavedProfile(action,id,name,button){
    if(profileBusy||applying||!info||!advancedToggle.checked)return;
    if(action==='rename')beginProfileRename(button,id,name);
    else manageProfile({action,id},name);
  }
  function beginProfileRename(button,id,name){
    cancelProfileRename?.();
    const row=button.closest('.settings-saved-profile-row');
    const previous=[...row.children];
    const editor=make('div','settings-saved-profile-edit');
    const input=make('input','settings-control settings-profile-rename-input');
    input.type='text';input.value=name;input.maxLength=120;input.autocomplete='off';
    input.setAttribute('aria-label','Profile name');
    const save=make('button','settings-profile-action','Save');save.type='button';
    const cancel=make('button','settings-profile-action','Cancel');cancel.type='button';
    function revert(){
      row.replaceChildren(...previous);
      cancelProfileRename=null;
    }
    function dismiss(){revert();button.focus({preventScroll:true});}
    function submit(){
      if(profileBusy)return;
      const updated=input.value.trim();
      if(!updated){status.textContent='Enter a profile name.';input.focus({preventScroll:true});return;}
      if(updated===name){dismiss();return;}
      manageProfile({action:'rename',id,name:updated},name);
    }
    editor.addEventListener('keydown',event=>{
      if(event.key==='Escape'){
        event.preventDefault();event.stopPropagation();dismiss();
      }else if(event.target===input&&event.key==='Enter'&&!event.isComposing){
        event.preventDefault();submit();
      }
    });
    save.addEventListener('click',submit);
    cancel.addEventListener('click',dismiss);
    cancelProfileRename=revert;
    editor.append(input,save,cancel);
    row.replaceChildren(editor);
    input.focus({preventScroll:true});input.select();
  }
  function savedProfileSummary(profile){
    return typeof profile?.id==='string'&&typeof profile.name==='string';
  }
  async function manageProfile(request,oldName){
    if(profileBusy||applying||!info||!advancedToggle.checked)return;
    const {action,id}=request;
    const startingInfo=info;
    const focused=document.activeElement;
    const restoreFocus=savedProfilesList.contains(focused);
    const renameInput=action==='rename'?savedProfilesList.querySelector('.settings-profile-rename-input'):null;
    profileBusy=true;
    syncProfile();
    apply.disabled=true;
    reset.disabled=true;
    status.textContent='Updating saved profiles…';
    try{
      const response=await fetch(`${endpoint}/profiles`,{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(request),
      });
      const result=await response.json();
      if(info!==startingInfo)return;
      if(!response.ok)throw Error(result.error||'Unable to update saved profiles');
      const profile=result.profile;
      if(!Array.isArray(result.profiles)||!result.profiles.every(savedProfileSummary)
        ||(action!=='delete'&&!savedProfileSummary(profile))){
        throw Error('Unable to read saved profiles');
      }
      if(action==='load'){
        const overrides=profile.overrides;
        if(!overrides||typeof overrides!=='object'||Array.isArray(overrides)
          ||Object.values(overrides).some(entries=>!Array.isArray(entries)||entries.some(entry=>!Array.isArray(entry)))){
          throw Error('Unable to read saved profiles');
        }
        buildAdvanced(overrides);
        draftProfileId=profile.id;
        profileApplyRequested=true;
        setProfilesOpen(false);
      }
      info.saved_profiles=result.profiles;
      delete info.saved_profiles_error;
      renderSavedProfiles();
      if(action==='create')status.textContent=`Saved profile “${profile.name}”.`;
      if(action==='load')status.textContent=`Loaded “${profile.name}” into the form. Apply to use it.`;
      if(action==='rename')status.textContent=`Renamed profile to “${profile.name}”.`;
      if(action==='delete')status.textContent=`Deleted profile “${oldName}”.`;
    }catch(error){
      if(info===startingInfo)status.textContent=error.message;
    }finally{
      profileBusy=false;
      if(info===startingInfo){
        const message=status.textContent;
        changed();
        status.textContent=message;
        if(dialog.open&&(restoreFocus||action==='load'||renameInput)){
          const replacement=!savedProfilesList.hidden&&Array.from(savedProfilesList.querySelectorAll('button')).find(button=>
            button.dataset.profileId===id&&button.dataset.profileAction===action);
          const target=renameInput?.isConnected?renameInput:replacement||(profileSelect.disabled?profileAdd:profileSelect);
          target.focus({preventScroll:true});
        }
      }
    }
  }
  function setSearch(open){
    search.parentElement.hidden=!open;
    searchToggle.setAttribute('aria-expanded',String(open));
    if(open)search.focus();
    else{search.value='';searchToggle.focus();}
    filterSettings();
  }
  function searchText(value){
    return value.trim().toLowerCase().replace(/\s+/g,' ');
  }
  function filterSettings(){
    if(!search)return;
    const panel=advancedToggle.checked?advancedPanel:normalPanel;
    const literal=search.value.trim();
    const query=searchText(literal);
    const shortFlag=/^-[a-z\d]+$/i.test(literal);
    let matches=0;
    for(const section of [...sharedPanel.children,...panel.children]){
      let sectionMatches=0;
      for(const row of section.querySelectorAll('.settings-row')){
        const flags=row.searchFlags||[];
        const text=row.searchText;
        const match=shortFlag?flags.includes(literal)
          :text.includes(query)||flags.some(flag=>flag.toLowerCase().includes(query));
        row.hidden=row.unavailable||!match;
        if(!row.hidden)sectionMatches++;
      }
      section.hidden=sectionMatches===0;
      matches+=sectionMatches;
    }
    searchClear.hidden=!search.value;
    searchEmpty.hidden=!query||matches>0;
  }
  function syncProfile(){
    const active=advancedToggle.checked;
    const busy=applying||profileBusy;
    advancedPanel.hidden=!active;
    normalPanel.hidden=active;
    advancedPanel.disabled=busy||!active;
    sharedPanel.disabled=busy;
    normalPanel.disabled=busy||active;
    advancedToggle.disabled=busy||(!active&&!advancedControls.size);
    profileAdd.hidden=!active;
    profileAdd.disabled=busy||!active||!advancedControls.size||!!info.saved_profiles_error;
    savedProfiles.hidden=!active;
    savedProfiles.disabled=busy||!active;
    if(!active)setProfilesOpen(false);
    const method=controls.get('spec_method').value;
    for(const key of ['draft_model','draft_tokens','draft_min']){
      const field=controls.get(key);
      field.closest('.settings-row').unavailable=method==='none';
      field.disabled=method==='none';
    }
    controls.get('draft_model').required=method!=='none'&&method!=='draft-mtp';
    filterSettings();
  }
  function build() {
    normalPanel.replaceChildren();
    controls.clear();loraList=null;loraAdd=null;resolutionPresetButtons=[];
    for(const [title,fields] of groups) {
      const section=make('section','settings-category');
      section.append(make('h3','',title));
      const list=make('div','settings-list');
      for(const [key,label,type,description,a,b,c] of fields) {
        if(type==='presets'){
          const row=make('div','settings-row resolution-presets');
          const text=make('div','settings-label');
          text.append(make('span','settings-name',label),make('small','settings-description',description));
          const buttons=make('div','resolution-preset-list');
          for(const [caption,width,height] of resolutionPresets){
            const button=make('button','resolution-preset',caption);
            button.type='button';button.disabled=true;button.setAttribute('aria-pressed','false');
            button.addEventListener('click',()=>{
              const widthField=controls.get('width'),heightField=controls.get('height');
              if(applying||!widthField||!heightField)return;
              widthField.value=width;heightField.value=height;
              syncResolutionPresets();changed();
            });
            resolutionPresetButtons.push({button,width,height});buttons.append(button);
          }
          row.append(text,buttons);list.append(row);continue;
        }
        if(type==='loras'){
          const row=make('div','settings-row settings-path lora-setting');
          const text=make('div','settings-label');
          text.append(make('span','settings-name',label),make('small','settings-description',description));
          loraList=make('div','lora-list');
          loraAdd=make('button','lora-add','+ Add LoRA');loraAdd.type='button';
          loraAdd.onclick=()=>{if(loraList.children.length<16){addLora();changed();}};
          row.append(text,loraList,loraAdd);list.append(row);continue;
        }
        const row=make(type==='text'?'div':'label','settings-row'+(type==='text'?' settings-path':''));
        if(!isImage)row.searchText=searchText(`${label} ${description}`);
        const text=make('div','settings-label');
        text.append(make('span','settings-name',label),make('small','settings-description',description));
        const field=make(type==='select'?'select':'input','settings-control');
        field.name=key;
        if(type==='select'){
          for(const item of a){
            const [value,caption]=Array.isArray(item)?item:[item,item];
            const option=make('option','',caption);option.value=value;field.append(option);
          }
        } else if(type==='bool'){
          field.type='checkbox';field.classList.add('settings-switch');
        } else {
          field.type=type;
          if(type==='number'){field.min=a;field.max=b;field.step=c;}
          else {field.spellcheck=false;field.autocomplete='off';}
        }
        controls.set(key,field);
        if(type==='text'){
          field.setAttribute('aria-label',label);
          row.append(text,pathControl(field,isImage?'image':'gguf'));
        }else row.append(text,field);
        list.append(row);
      }
      section.append(list);normalPanel.append(section);
    }
  }
  function fillNormal(config) {
    if(loraList){loraList.replaceChildren();for(const entry of config.loras||[])addLora(entry);}
    for(const [key,field] of controls) {
      if(field.type==='checkbox')field.checked=config[key];
      else field.value=config[key];
    }
    for(const item of resolutionPresetButtons)item.button.disabled=false;
    syncResolutionPresets();
  }
  function fill(config){
    fillNormal(config);
    if(advancedToggle){
      modelsFolder.value=config.models_directory||'';
      advancedToggle.checked=!!config.advanced?.enabled;
      draftProfileId=config.advanced?.profile_id||null;
      profileApplyRequested=false;
      buildAdvanced(config.advanced?.overrides||{});
      renderSavedProfiles();
    }
    changed();
  }
  function normalValues(){
    const out={};
    for(const [key,field] of controls){
      out[key]=field.type==='checkbox'?field.checked:field.type==='number'?field.valueAsNumber:field.value;
    }
    if(loraList)out.loras=Array.from(loraList.children,row=>row.readValue());
    return out;
  }
  function advancedValues(){
    const overrides={...loadedOverrides};
    for(const [key,read] of advancedControls){
      const entries=read();
      if(entries.length)overrides[key]=entries;
      else delete overrides[key];
    }
    return overrides;
  }
  function values(){
    if(isImage)return normalValues();
    const models_directory=modelsFolder.value.trim();
    if(!advancedToggle.checked){
      return {...normalValues(),models_directory,advanced:{enabled:false,overrides:info.config.advanced?.overrides||{}}};
    }
    const advanced={enabled:true,overrides:advancedValues()};
    if(draftProfileId)advanced.profile_id=draftProfileId;
    return {advanced,models_directory};
  }
  function profileChanged(current){
    const saved=info.config.advanced||{enabled:false,overrides:{}};
    if(current.enabled!==saved.enabled)return true;
    if(!current.enabled)return false;
    const before=saved.overrides, after=current.overrides;
    return Object.keys(before).length!==Object.keys(after).length
      ||Object.keys(after).some(key=>JSON.stringify(after[key])!==JSON.stringify(before[key]));
  }
  function changed(){
    if(!info||applying||profileBusy){apply.disabled=true;return;}
    syncResolutionPresets();
    if(!isImage){
      syncProfile();
      reset.disabled=advancedToggle.checked&&!advancedControls.size;
    }else{
      const tile=controls.get('vae_tile_size');tile.disabled=!controls.get('vae_tiling').checked;tile.closest('.settings-row').hidden=tile.disabled;
    }
    if(loraAdd)loraAdd.disabled=loraList.children.length>=16;
    const current=values();
    const diff=Object.keys(current).filter(key=>key!=='advanced'&&JSON.stringify(current[key])!==JSON.stringify(info.config[key]));
    const profileChangedSinceSave=!isImage&&profileChanged(current.advanced);
    const selectionPending=current.advanced?.enabled&&(profileApplyRequested
      ||(current.advanced.profile_id||null)!==(info.config.advanced?.profile_id||null));
    const dirty=diff.length>0||profileChangedSinceSave||selectionPending;
    const reload=profileChangedSinceSave||selectionPending||diff.some(key=>!info.runtime.includes(key));
    apply.disabled=!dirty||!form.checkValidity()||info.loading;
    apply.textContent=reload?'Apply & reload':'Apply';
    const nextAction=isImage?'Applies to the next image.':'Applies to the next response.';
    status.textContent=dirty?(reload?'Model will reload.':nextAction)
      :(advancedToggle&&!advancedControls.size?(info.advanced_error||'Advanced settings are currently unavailable.'):'');
  }
  async function load(){
    if(applying||profileBusy)return;
    status.textContent='Loading settings…'; apply.disabled=true; reset.disabled=true;
    info=null;
    if(advancedToggle){
      normalPanel.disabled=true;advancedPanel.disabled=true;advancedToggle.disabled=true;sharedPanel.disabled=true;
      profileAdd.disabled=true;savedProfiles.disabled=true;
    }
    try{
      const response=await fetch(endpoint,{cache:'no-store'});
      if(!response.ok)throw Error('Settings unavailable');
      info=await response.json();
      reset.disabled=false;fill(info.config);
    }catch(error){status.textContent=error.message;}
  }
  build();
  if(sharedPanel){
    const section=make('section','settings-category');
    const list=make('div','settings-list');
    const row=make('div','settings-row settings-path');
    const label=make('div','settings-label');
    label.append(make('span','settings-name','Models folder'),
      make('small','settings-description','Lists local GGUF models in the chat selector for both profiles.'));
    modelsFolder=make('input','settings-control');
    modelsFolder.type='text';modelsFolder.spellcheck=false;modelsFolder.autocomplete='off';
    modelsFolder.setAttribute('aria-label','Models folder');
    row.searchText='models folder directory shared local gguf';row.searchFlags=['--models-dir'];
    row.append(label,pathControl(modelsFolder,'directory'));list.append(row);section.append(list);sharedPanel.append(section);
  }
  if(search){
    profileAdd.addEventListener('click',()=>manageProfile({action:'create',overrides:advancedValues()}));
    profileSelect.addEventListener('click',()=>setProfilesOpen(savedProfilesList.hidden));
    settingsBody.addEventListener('scroll',fitProfileList,{passive:true});
    window.addEventListener('resize',fitProfileList);
    document.addEventListener('pointerdown',event=>{
      if(!savedProfilesList.hidden&&!savedProfiles.contains(event.target))setProfilesOpen(false);
    });
    savedProfiles.addEventListener('focusout',event=>{
      if(event.relatedTarget&&!savedProfiles.contains(event.relatedTarget))setProfilesOpen(false);
    });
    savedProfiles.addEventListener('keydown',event=>{
      if(event.key!=='Escape'||savedProfilesList.hidden)return;
      event.preventDefault();event.stopPropagation();
      setProfilesOpen(false);profileSelect.focus();
    });
    searchToggle.addEventListener('click',()=>setSearch(search.parentElement.hidden));
    search.addEventListener('input',filterSettings);
    search.addEventListener('search',filterSettings);
    search.addEventListener('keydown',event=>{
      if(event.key==='Escape'){event.preventDefault();event.stopPropagation();setSearch(false);}
    });
    searchClear.addEventListener('click',()=>{search.value='';filterSettings();search.focus();});
    dialog.addEventListener('close',()=>{
      setProfilesOpen(false);
      search.parentElement.hidden=true;
      searchToggle.setAttribute('aria-expanded','false');
      search.value='';
      filterSettings();
    });
    advancedToggle.addEventListener('change',()=>{settingsBody.scrollTop=0;});
  }
  document.querySelector(buttonId).addEventListener('click',load);
  form.addEventListener('input',changed);
  reset.onclick=()=>{
    if(!info||applying||profileBusy)return;
    if(advancedToggle?.checked){
      buildAdvanced({});
      draftProfileId=null;profileApplyRequested=false;
      renderSavedProfiles();
    }
    else fillNormal(info.defaults);
    changed();
  };
  form.addEventListener('submit',async e=>{
    e.preventDefault();if(!info||applying||profileBusy||apply.disabled||!form.checkValidity())return;
    const candidate=values();
    applying=true;apply.disabled=true;reset.disabled=true;
    status.textContent=apply.textContent.includes('reload')?'Reloading model…':'Applying…';
    if(advancedToggle)syncProfile();
    for(const field of controls.values())field.disabled=true;
    for(const item of resolutionPresetButtons)item.button.disabled=true;
    if(loraList)for(const field of loraList.parentElement.querySelectorAll('input,button'))field.disabled=true;
    try{
      const response=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(candidate)});
      const data=await response.json();
      if(!response.ok)throw Error(data.error||'Unable to apply settings');
      info=data;fill(info.config);
      if(isImage)await refreshImageTool();
      else window.quantruRefreshReasoning();
      status.textContent='Settings saved.';
    }catch(error){status.textContent=error.message;}
    finally{
      applying=false;reset.disabled=false;
      for(const field of controls.values())field.disabled=false;
      for(const item of resolutionPresetButtons)item.button.disabled=false;
      if(loraList)for(const field of loraList.parentElement.querySelectorAll('input,button'))field.disabled=false;
      const message=status.textContent;changed();status.textContent=message;
    }
  });
  }
  initialize('.llama-settings:not(.image-settings)','#llama-settings-form','#llama-settings-open','/api/settings',llamaGroups,false);
  initialize('.image-settings','#image-settings-form','#image-settings-open','/api/image/settings',imageGroups,true);
})();
