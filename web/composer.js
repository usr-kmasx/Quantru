const form = document.querySelector('.composer');
const input = form.querySelector('textarea');
const send = form.querySelector('.send');
const modelControl=form.querySelector('.model-control');
const modelToggle=modelControl.querySelector('.model-toggle');
const modelLabel=modelControl.querySelector('.model-label');
const modelMenu=modelControl.querySelector('.model-menu');
let modelSelection={folder:false,selected:'',name:''}, modelChanging=false, modelMenuRequest=0;
const sendIcon = send.innerHTML;
const stopIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor" stroke="none"/></svg>';
let activeRequest = null;
let activeShellId = null;
function cancelShellRequest(){
  if(activeShellId)fetch('/api/shell/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:activeShellId}),keepalive:true}).catch(()=>{});
}
window.addEventListener('pagehide',cancelShellRequest);
function stopGeneration() {
  if (!activeRequest || activeRequest.signal.aborted) return;
  cancelShellRequest();
  activeRequest.abort();
  update();
}
const files = document.querySelector('#files');
const attachments = document.querySelector('.attachments');
let selectedFiles = [];
let htmlEditTarget = null, htmlToolEnabled = false;
const htmlEditChip = document.createElement('span');
htmlEditChip.className = 'attachment-preview';
const htmlEditLabel = document.createElement('span');
htmlEditLabel.textContent = 'Editing HTML';
const htmlEditCancel = document.createElement('button');
htmlEditCancel.type = 'button';
htmlEditCancel.className = 'attachment-remove';
htmlEditCancel.textContent = '×';
htmlEditCancel.title = 'Cancel HTML editing';
htmlEditCancel.setAttribute('aria-label', htmlEditCancel.title);
htmlEditChip.append(htmlEditLabel,htmlEditCancel);
htmlEditCancel.onclick = () => {
  setHtmlEditTarget(null);
  input.focus();
  update();
};
function setHtmlEditTarget(target) {
  htmlEditTarget = target?.block_id ? target : null;
  htmlToolEnabled = !!htmlEditTarget;
  if (htmlEditTarget) {
    htmlEditChip.title = 'HTML from response '+target.block_id.split(':')[0];
    attachments.prepend(htmlEditChip);
  } else htmlEditChip.remove();
}
function canSelectHtmlEdit() {
  return (ready || busy || remotePending) && !historyBusy && historyReady && !document.body.classList.contains('voice-active');
}
function startHtmlEdit(target) {
  if (!canSelectHtmlEdit()) return;
  cancelEdit();
  setHtmlEditTarget(target);
  input.focus();
  update();
}
function canStartHtmlRepair() {
  return !busy && !remotePending && ready && !modelSyncPending && !historyBusy && historyReady &&
    !document.body.classList.contains('voice-active');
}
function startHtmlRepair(id, seq, generationId) {
  if (id !== chatId || !canStartHtmlRepair()) return;
  document.querySelector('.html-preview').close();
  cancelEdit();
  const turn = {
    text:'Repair HTML validation errors', files:[], content:null, answer:'',
    html_edit:true, htmlTarget:{repair:seq,generation_id:generationId}
  };
  turns.push(turn);
  generate(turn,true);
}
const viewer = document.querySelector('.image-viewer');
const viewerImage = viewer.querySelector('img');
let viewerURL = null;
function openPreview(file) {
  if (viewerURL) URL.revokeObjectURL(viewerURL);
  viewerURL = URL.createObjectURL(file);
  viewerImage.src = viewerURL;
  viewerImage.alt = file.name;
  if (!viewer.open) viewer.showModal();
}
viewer.querySelector('.viewer-close').onclick = () => viewer.close();
viewer.addEventListener('click', e => { if (e.target === viewer) viewer.close(); });
viewer.addEventListener('close', () => {
  viewerImage.removeAttribute('src');
  if (viewerURL) URL.revokeObjectURL(viewerURL);
  viewerURL = null;
});
function renderAttachments() {
  for (const img of attachments.querySelectorAll('img[data-preview-url]')) {
    URL.revokeObjectURL(img.dataset.previewUrl);
  }
  attachments.replaceChildren();
  if(htmlToolEnabled)attachments.append(htmlEditChip);
  selectedFiles.forEach((file, i) => {
    const item = document.createElement('div');
    item.className = 'attachment-preview' + (file.type.startsWith('image/') ? ' image-preview' : '');
    item.title = file.name;
    if (file.type.startsWith('image/')) {
      const img = document.createElement('img');
      const url = URL.createObjectURL(file);
      img.src = url;
      img.dataset.previewUrl = url;
      img.alt = file.name;
      img.tabIndex = 0;
      img.setAttribute('role','button');
      img.setAttribute('aria-label','View ' + file.name);
      img.onclick = () => openPreview(file);
      img.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openPreview(file); } };
      item.append(img);
    } else {
      const name = document.createElement('span');
      name.textContent = file.name;
      item.append(name);
    }
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'attachment-remove';
    remove.textContent = '×';
    remove.title = 'Remove attachment';
    remove.setAttribute('aria-label', 'Remove ' + file.name);
    remove.onclick = () => { selectedFiles.splice(i, 1); renderAttachments(); update(); };
    item.append(remove);
    attachments.append(item);
  });
}
function readFile(file) {
  return new Promise((resolve,reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}
const documentExt=/\.(pdf|docx|xlsx|txt|md|markdown|csv|tsv|json|xml|yaml|yml|toml|ini|cfg|conf|log|rst|py|js|ts|jsx|tsx|html|css|c|h|cpp|hpp|rs|go|java|kt|sh|bash|zsh|fish|sql|rb|php|lua|swift|cs|vue|svelte|cmake|dockerfile)$/i;
function isDocument(file){return documentExt.test(file.name)||/^(makefile|dockerfile|cmakelists\.txt|readme|license)$/i.test(file.name);}
async function mediaPart(file) {
  const url = await readFile(file);
  if (file.type.startsWith('image/')) return {type:'image_url',image_url:{url}};
  if(isDocument(file))return {type:'document',name:file.name,data:url.split(',')[1]};
  const format = ({'audio/mpeg':'mp3','audio/mp4':'m4a','audio/x-wav':'wav'})[file.type] || file.name.split('.').pop().toLowerCase();
  return {type:'input_audio',input_audio:{data:url.split(',')[1],format}};
}
const reasoningControl=form.querySelector('.reasoning-control');
const reasoningToggle=reasoningControl.querySelector('.reasoning-toggle');
const reasoningMenu=reasoningControl.querySelector('.reasoning-menu');
let reasoningCaps={native:[],supported:null,vision:null,audio:null,unlimited_default:true,model:null,revision:null};
let modelSyncPending=true,reasoningRequest=0;
let reasoningLevel='default';
let reasoningModel=null;
try{reasoningLevel=sessionStorage.getItem('quantru.reasoning')||'default';reasoningModel=sessionStorage.getItem('quantru.reasoningModel');}catch(_){}
const reasoningLabels={off:'Off',minimal:'Minimal',low:'Low',medium:'Medium',high:'High',xhigh:'Extra High',max:'Max'};
const reasoningBudgets={low:'512 tokens',medium:'2,048 tokens',high:'8,192 tokens',max:'32,768 tokens'};
function reasoningOptions(){return ['default','off',...(reasoningCaps.native.length?reasoningCaps.native:['low','medium','high','max'])];}
function reasoningLabel(level){return level==='default'?(reasoningCaps.unlimited_default?'Unlimited':'Default'):reasoningLabels[level]||level;}
function closeReasoning(){reasoningMenu.hidden=true;reasoningToggle.setAttribute('aria-expanded','false');}
function setReasoning(level){
  reasoningLevel=reasoningOptions().includes(level)?level:'default';
  try{sessionStorage.setItem('quantru.reasoning',reasoningLevel);if(reasoningModel)sessionStorage.setItem('quantru.reasoningModel',reasoningModel);}catch(_){}
  updateReasoning();closeReasoning();
}
function updateReasoning(){
  reasoningControl.hidden=reasoningCaps.supported===false||modelUnconfigured;
  reasoningToggle.disabled=busy||modelSyncPending;
  reasoningToggle.classList.toggle('active',reasoningLevel!=='off'&&reasoningLevel!=='default');
  reasoningToggle.title=modelSyncPending?'Checking model capabilities…':reasoningCaps.supported===null?'Reasoning: not verified yet':('Reasoning: '+reasoningLabel(reasoningLevel));
  reasoningToggle.setAttribute('aria-label',reasoningToggle.title);
  if(busy||modelSyncPending||reasoningControl.hidden)closeReasoning();
}
function renderReasoningMenu(){
  reasoningMenu.replaceChildren();
  if(reasoningCaps.supported===null){
    const note=document.createElement('small');note.textContent='Compatibility not verified until model loads.';reasoningMenu.append(note);
  }
  for(const level of reasoningOptions()){
    const item=document.createElement('button');item.type='button';item.setAttribute('role','menuitemradio');
    item.setAttribute('aria-checked',String(level===reasoningLevel));
    const label=document.createElement('span');label.textContent=reasoningLabel(level);
    item.append(label);
    if(!reasoningCaps.native.length&&reasoningBudgets[level]){const hint=document.createElement('small');hint.textContent=reasoningBudgets[level];item.append(hint);}
    const check=document.createElement('span');check.className='reasoning-check';check.textContent='✓';check.setAttribute('aria-hidden','true');item.append(check);
    item.onclick=()=>{setReasoning(level);reasoningToggle.focus();};
    reasoningMenu.append(item);
  }
}
reasoningToggle.onclick=()=>{if(!reasoningMenu.hidden){closeReasoning();return;}renderReasoningMenu();reasoningMenu.hidden=false;reasoningToggle.setAttribute('aria-expanded','true');};
document.addEventListener('pointerdown',e=>{if(!reasoningControl.contains(e.target))closeReasoning();});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!reasoningMenu.hidden){closeReasoning();reasoningToggle.focus();e.stopPropagation();}});
function closeModelMenu(){
  modelMenuRequest++;
  modelMenu.hidden=true;
  modelToggle.setAttribute('aria-expanded','false');
}
function updateModelSelector(){
  modelControl.hidden=!modelSelection.folder;
  modelLabel.textContent=modelSelection.name||'Choose model';
  modelToggle.title=modelSelection.name?'Chat model: '+modelSelection.name:'Choose chat model';
  modelToggle.disabled=busy||remotePending||modelChanging;
  if((modelControl.hidden||busy||remotePending)&&!modelMenu.hidden)closeModelMenu();
}
function modelMenuNote(text){
  const note=document.createElement('p');note.className='model-menu-note';note.textContent=text;
  modelMenu.append(note);
}
async function changeDefaultModel(id){
  if(modelChanging||busy||remotePending||id===modelSelection.selected)return;
  modelChanging=true;
  for(const button of modelMenu.querySelectorAll('button'))button.disabled=true;
  update();renderIdleStatus();
  try{
    const response=await fetch('/api/models/selection',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:id})});
    const data=await response.json();
    if(!response.ok)throw Error(data.error||'Could not switch model.');
    modelSelection=data;
    closeModelMenu();
    window.quantruRefreshReasoning();
  }catch(error){
    modelMenu.querySelector('.model-menu-note')?.remove();
    modelMenuNote(error.message);
  }finally{
    modelChanging=false;
    for(const button of modelMenu.querySelectorAll('button'))button.disabled=button.dataset.model===modelSelection.selected;
    renderIdleStatus();update();
  }
}
function renderModelMenu(data){
  modelMenu.replaceChildren();
  const counts=new Map();
  for(const model of data.models)counts.set(model.name,(counts.get(model.name)||0)+1);
  const options=[{id:'',name:'Use model from settings'},...data.models];
  for(const {id,name} of options){
    const option=document.createElement('button');option.type='button';option.dataset.model=id;
    option.setAttribute('aria-pressed',String(id===data.selected));
    option.disabled=id===data.selected;
    const label=document.createElement('span');label.textContent=name;option.append(label);
    if(counts.get(name)>1){const detail=document.createElement('small');detail.textContent=id;option.append(detail);}
    option.onclick=()=>changeDefaultModel(id);
    modelMenu.append(option);
  }
  if(data.error||!data.models.length)modelMenuNote(data.error||'No GGUF models found in this folder.');
}
modelToggle.onclick=async()=>{
  if(!modelMenu.hidden){closeModelMenu();return;}
  const request=++modelMenuRequest;
  modelMenu.hidden=false;modelToggle.setAttribute('aria-expanded','true');
  modelMenu.replaceChildren();modelMenuNote('Finding models…');
  try{
    const response=await fetch('/api/models/catalog',{cache:'no-store'});
    if(!response.ok)throw Error('The model list is unavailable.');
    const data=await response.json();
    if(request!==modelMenuRequest)return;
    modelSelection=data;
    update();renderModelMenu(data);
  }catch(error){
    if(request!==modelMenuRequest)return;
    modelMenu.replaceChildren();modelMenuNote(error.message);
  }
};
document.addEventListener('pointerdown',event=>{
  if(!modelChanging&&!modelMenu.hidden&&!modelControl.contains(event.target))closeModelMenu();
});
document.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||modelMenu.hidden||modelChanging)return;
  event.preventDefault();closeModelMenu();modelToggle.focus({preventScroll:true});
});
async function refreshReasoning(){
  const request=++reasoningRequest;
  try{
    const r=await fetch('/api/reasoning',{cache:'no-store'});if(!r.ok)return;
    const c=await r.json();
    if(request!==reasoningRequest)return false;
    const changed=JSON.stringify(c)!==JSON.stringify(reasoningCaps);
    if(reasoningModel&&reasoningModel!==c.model)reasoningLevel='default';
    reasoningModel=c.model;reasoningCaps=c;
    if(c.model_selection&&!modelChanging){modelSelection=c.model_selection;updateModelSelector();}
    if(c.supported===false||!reasoningOptions().includes(reasoningLevel))reasoningLevel='default';
    if(changed){try{sessionStorage.setItem('quantru.reasoning',reasoningLevel);sessionStorage.setItem('quantru.reasoningModel',reasoningModel);}catch(_){}if(!reasoningMenu.hidden)renderReasoningMenu();}
    updateReasoning();
    return true;
  }catch(_){return false;}
}
// Only the phone/tablet browser uses a bounded conversation viewport.
const mobileChatLayout=mobileClient&&(navigator.maxTouchPoints>0||window.matchMedia('(any-pointer: coarse)').matches);
document.documentElement.classList.toggle('mobile-chat-layout',mobileChatLayout);
let composerMeasureKey=null,chatViewportHeight=0,chatViewportTopOffset=0,viewportFrame=0;
function syncComposerViewport(visual=window.visualViewport){
  if(!mobileChatLayout){resizeComposer();return;}
  // Keep the app inside the visual viewport, without adding document
  // padding or scrolling the document to compensate for the keyboard.
  // Ignore pinch zoom: the browser owns the zoomed viewport.
  if(visual&&Math.abs(visual.scale-1)>=.01)return;
  const height=Math.max(1,Math.round(visual?.height||window.innerHeight));
  const top=Math.max(0,Math.round(visual?.offsetTop||0));
  const resized=height!==chatViewportHeight;
  const root=document.documentElement;
  if(resized){
    chatViewportHeight=height;
    root.style.setProperty('--chat-viewport-height',height+'px');
  }
  if(top!==chatViewportTopOffset){
    chatViewportTopOffset=top;
    root.style.setProperty('--chat-viewport-top',top+'px');
  }
  resizeComposer();
  if(resized&&followLatest)scheduleFollow();
}
function scheduleComposerViewport(){
  if(viewportFrame)return;
  viewportFrame=requestAnimationFrame(()=>{
    viewportFrame=0;syncComposerViewport();
  });
}
function resizeComposer(){
  const width=form.getBoundingClientRect().width;
  if(!width)return;
  const expanded=form.classList.contains('expanded');
  const visual=window.visualViewport;
  const viewport=mobileChatLayout?chatViewportHeight||Math.max(1,Math.floor(window.innerHeight)):Math.max(1,Math.floor(visual&&Math.abs(visual.scale-1)<.01?Math.min(window.innerHeight,visual.height):window.innerHeight));
  const limit=mobileChatLayout?Math.max(36,Math.floor(Math.min(expanded?viewport*.65:Math.min(240,viewport*.55),viewport-132))):expanded?Math.max(36,Math.floor(viewport*.65)):240;
  const key=JSON.stringify([input.value,width,expanded,expanded?viewport:0,limit,reasoningControl.hidden,modelControl.hidden,modelSelection.name]);
  if(key===composerMeasureKey)return;
  // Measure the compact and multiline layouts independently of the focused
  // textarea. Status polling must never temporarily shrink the real editor.
  const mirror=form.cloneNode(true);
  mirror.classList.remove('multiline','expanded');
  mirror.classList.add('composer-measure');
  mirror.inert=true;mirror.setAttribute('aria-hidden','true');
  mirror.style.width=width+'px';
  mirror.querySelectorAll('[id]').forEach(node=>node.removeAttribute('id'));
  mirror.querySelectorAll('input[type=file],.reasoning-menu,.tool-menu,.model-menu').forEach(node=>node.remove());
  const field=mirror.querySelector('textarea');
  field.value=input.value;field.tabIndex=-1;
  Object.assign(field.style,{height:'0px',minHeight:'0px',maxHeight:'none'});
  document.body.append(mirror);
  let multi,height;
  try{
    const style=getComputedStyle(field);
    const lineHeight=parseFloat(style.lineHeight)||24;
    const padding=(parseFloat(style.paddingTop)||0)+(parseFloat(style.paddingBottom)||0);
    multi=expanded||field.scrollHeight>lineHeight+padding+2;
    mirror.classList.toggle('multiline',multi);
    height=Math.min(Math.max(multi?36:24,field.scrollHeight),limit);
  }finally{mirror.remove();}
  composerMeasureKey=key;
  if(expanded){
    const cap=viewport+'px';
    if(form.style.getPropertyValue('--composer-viewport')!==cap)form.style.setProperty('--composer-viewport',cap);
  }else if(form.style.getPropertyValue('--composer-viewport'))form.style.removeProperty('--composer-viewport');
  form.classList.toggle('multiline',multi);
  if(input.style.height!==height+'px'){
    input.style.height=height+'px';
    if(mobileChatLayout&&followLatest)scheduleFollow();
  }
}
function update() {
  const stopping = busy && activeRequest?.signal.aborted;
  const mode = busy ? 'stop' : 'send';
  if (send.dataset.mode !== mode) {
    send.dataset.mode = mode;
    send.innerHTML = busy ? stopIcon : sendIcon;
    send.title = busy ? 'Stop generating' : 'Send';
    send.setAttribute('aria-label', send.title);
  }
  send.disabled = busy ? !!stopping : ((!input.value.trim() && (htmlToolEnabled || !selectedFiles.length)) || !ready || modelChanging || modelSyncPending || !historyReady || historyBusy || remotePending || document.body.classList.contains('voice-active'));
  updateActions();
  historyControls();
  updateToolMenu();
  updateModelSelector();
  updateReasoning();
  resizeComposer();
}
const toolControl = form.querySelector('.tool-control');
const toolToggle = toolControl.querySelector('.tool-toggle');
const toolMenu = toolControl.querySelector('.tool-menu');
const toolRows = [...toolMenu.querySelectorAll('input[data-tool]')];
const previousSelections = {};
let imageToolAvailable = false;
for (const row of toolRows) {
  const name = row.dataset.tool;
  if (name === 'pencil') continue;
  try { previousSelections[name] = sessionStorage.getItem('quantru.' + name + 'Tool') === '1'; }
  catch (_) {}
}
function activeTools() {
  return toolRows.filter(row => {
    const name = row.dataset.tool;
    if (name === 'pencil') return htmlToolEnabled;
    return previousSelections[name] && (name !== 'image' || imageToolAvailable);
  }).map(row => row.dataset.tool);
}
function closeToolMenu(focus=false) {
  toolMenu.hidden = true;
  toolToggle.setAttribute('aria-expanded', 'false');
  if (focus) toolToggle.focus({preventScroll:true});
}
function updateToolMenu() {
  const active = activeTools();
  toolToggle.disabled = busy;
  if (busy && !toolMenu.hidden) closeToolMenu();
  toolToggle.classList.toggle('active', active.length > 0);
  toolToggle.querySelector('.tool-indicator').hidden = active.length === 0;
  toolToggle.title = active.length ? 'Tools (' + active.length + ' active)' : 'Tools';
  toolToggle.setAttribute('aria-label', toolToggle.title);
  for (const row of toolRows) {
    const name = row.dataset.tool;
    row.checked = active.includes(name);
    row.disabled = busy || (name === 'image' && !imageToolAvailable) || (name === 'pencil' && !htmlEditTarget);
    if (name === 'image') row.closest('label').title = imageToolAvailable ? '' : 'Image backend unavailable';
  }
  toolMenu.querySelector('.pencil-note').hidden = !!htmlEditTarget;
}
toolToggle.onclick = () => {
  if (!toolMenu.hidden) { closeToolMenu(); return; }
  toolMenu.hidden = false;
  toolToggle.setAttribute('aria-expanded', 'true');
};
toolMenu.onchange = event => {
  const {tool} = event.target.dataset;
  if (tool === 'pencil') {
    htmlToolEnabled = !!htmlEditTarget && event.target.checked;
    renderAttachments();
  } else if (tool) {
    previousSelections[tool] = event.target.checked;
    try { sessionStorage.setItem('quantru.' + tool + 'Tool', event.target.checked ? '1' : '0'); } catch (_) {}
  }
  update();
};
document.addEventListener('pointerdown', event => {
  if (!toolMenu.hidden && !toolControl.contains(event.target)) closeToolMenu();
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || toolMenu.hidden) return;
  event.preventDefault();
  closeToolMenu(toolControl.contains(document.activeElement));
});
let imageStatusRequest = 0;
async function refreshImageTool() {
  const request = ++imageStatusRequest;
  try {
    const response = await fetch('/api/image/status', {cache:'no-store'});
    if (!response.ok) return;
    const data = await response.json();
    if (request !== imageStatusRequest) return;
    imageToolAvailable = !!data.available;
    update();
  } catch (_) {}
}
refreshImageTool();
setInterval(refreshImageTool, 5000);
// Undo/redo belongs only to the unsent composer draft. Keep it independent
// of WebKit's platform key bindings and of chat/tool state.
const draftUndo=[],draftRedo=[];
let draftBefore=null,draftGroup=null,draftLast=null;
function draftSnapshot(){
  return {text:input.value,start:input.selectionStart,end:input.selectionEnd,direction:input.selectionDirection};
}
function resetDraftUndo(){
  draftUndo.length=0;draftRedo.length=0;
  draftBefore=null;draftGroup=null;draftLast=draftSnapshot();
}
function draftRestore(state){
  input.value=state.text;
  input.setSelectionRange(state.start,state.end,state.direction||'none');
  draftLast=draftSnapshot();draftBefore=null;draftGroup=null;
  update();
}
function draftHistory(redo){
  // A programmatic text replacement is a separate editing boundary.
  if(draftLast&&draftLast.text!==input.value)resetDraftUndo();
  const from=redo?draftRedo:draftUndo,to=redo?draftUndo:draftRedo;
  if(!from.length)return;
  to.push(draftSnapshot());
  draftRestore(from.pop());
}
resetDraftUndo();
input.addEventListener('beforeinput',e=>{
  if(e.inputType==='historyUndo'||e.inputType==='historyRedo'){
    if(e.cancelable){e.preventDefault();draftHistory(e.inputType==='historyRedo');}
    return;
  }
  if(draftLast.text!==input.value)resetDraftUndo();
  draftBefore=draftSnapshot();
});
input.addEventListener('input',e=>{
  const before=draftBefore||draftLast;
  const after=draftSnapshot();
  draftBefore=null;
  // Tool activation and external text mutations keep their original behavior.
  if(input.value!==after.text||!e.isTrusted&&e.inputType===undefined){
    resetDraftUndo();update();return;
  }
  if(before.text!==after.text){
    const type=e.inputType||'',now=performance.now();
    const groupable=['insertText','deleteContentBackward','deleteContentForward'].includes(type);
    const contiguous=draftGroup&&draftGroup.type===type&&now-draftGroup.time<750
      &&before.start===before.end&&before.start===draftGroup.end;
    if(!groupable||!contiguous){
      draftUndo.push(before);
      if(draftUndo.length>100)draftUndo.shift();
    }
    draftRedo.length=0;
    draftGroup=groupable&&before.start===before.end&&after.start===after.end
      ?{type,time:now,end:after.end}:null;
  }
  draftLast=draftSnapshot();update();
});
input.addEventListener('keydown',e=>{
  if(e.isComposing||e.altKey||e.metaKey||!e.ctrlKey||e.key.toLowerCase()!=='z')return;
  e.preventDefault();e.stopPropagation();
  draftHistory(e.shiftKey);
});
form.querySelector('.add').addEventListener('click', () => files.click());
files.addEventListener('change', () => {
  const accepted=Array.from(files.files).filter(f=>f.type.startsWith('image/')||f.type.startsWith('audio/')||/\.(wav|mp3|flac|ogg|m4a)$/i.test(f.name)||isDocument(f));
  for(const file of accepted){
    if(selectedFiles.length>=16|| (isDocument(file)&&file.size>20*1024*1024)||selectedFiles.reduce((n,f)=>n+f.size,0)+file.size>45*1024*1024){status.textContent='Attachment limit exceeded (20 MiB per document, 45 MiB total).';continue;}
    selectedFiles.push(file);
  }
  files.value = '';
  renderAttachments();
  update();
});
const expandEditor=form.querySelector('.expand');
expandEditor.addEventListener('pointerdown',e=>{
  if(document.activeElement===input)e.preventDefault();
});
expandEditor.addEventListener('click', () => {
  form.classList.toggle('expanded');
  update();
  input.focus({preventScroll:true});
});
input.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (!busy && !send.disabled) form.requestSubmit();
  }
});
// Slash and semicolon are focus shortcuts only outside editable controls.
document.addEventListener('keydown',e=>{
  if(e.defaultPrevented||e.isComposing||e.repeat||e.ctrlKey||e.altKey||e.metaKey||!['/',';'].includes(e.key))return;
  const target=e.target;
  if(target instanceof Element&&(target.isContentEditable||target.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"]),iframe,[role="textbox"]')))return;
  if(document.querySelector('dialog[open],.chat-menu,.reasoning-menu:not([hidden])')||document.body.classList.contains('panel-open'))return;
  if(input.disabled||input.readOnly)return;
  input.focus({preventScroll:true});
  if(document.activeElement===input)e.preventDefault();
});
const messages = document.querySelector('.messages');
const chatScroll=mobileChatLayout?messages:document.scrollingElement;
const chatScrollEvents=mobileChatLayout?messages:window;
function chatViewportTop(){
  return mobileChatLayout?messages.getBoundingClientRect().top:(window.visualViewport?.offsetTop||0);
}
let followLatest = true;
let followFrame=0,lastChatTop=chatScroll.scrollTop;
let manualScrollUntil=0,manualScrollDirection=0,manualChatScroll=false;
function nearBottom(){
  return chatScroll.scrollHeight-chatScroll.clientHeight-chatScroll.scrollTop<=32;
}
function cancelFollow(){
  if(followFrame)cancelAnimationFrame(followFrame);
  followFrame=0;
}
function pauseFollow(){
  followLatest=false;cancelFollow();
}
function setChatTop(top){
  const target=Math.max(0,Math.min(top,chatScroll.scrollHeight-chatScroll.clientHeight));
  if(Math.abs(chatScroll.scrollTop-target)<.5)return;
  manualScrollUntil=0;
  chatScroll.scrollTop=target;
  lastChatTop=chatScroll.scrollTop;
}
function scheduleFollow(){
  if(!followLatest||followFrame)return;
  followFrame=requestAnimationFrame(()=>{
    followFrame=0;
    if(followLatest)setChatTop(chatScroll.scrollHeight);
  });
}
function noteManualScroll(direction){
  manualScrollDirection=direction;
  manualScrollUntil=performance.now()+1000;
  if(direction<0)pauseFollow();
  else if(direction>0&&nearBottom())followLatest=true;
}
function innerScrollTarget(target){
  return target instanceof Element&&!!target.closest('textarea,input,select,dialog,.quantru-panel,.composer-dock,.thinking-text,.code-block pre,.shell-run-output,.katex-display,.markdown eqn,.markdown table');
}
chatScrollEvents.addEventListener('scroll',()=>{
  const top=chatScroll.scrollTop,delta=top-lastChatTop;
  manualChatScroll=performance.now()<=manualScrollUntil&&Math.abs(delta)>.5;
  if(manualChatScroll){
    if(delta<0&&manualScrollDirection<=0)pauseFollow();
    else if(delta>0&&manualScrollDirection>=0&&nearBottom())followLatest=true;
  }
  lastChatTop=top;
},{passive:true});
messages.addEventListener('pointerdown',e=>{
  if(!innerScrollTarget(e.target))pauseFollow();
},{passive:true});
window.addEventListener('wheel',e=>{
  if(e.ctrlKey||e.defaultPrevented||innerScrollTarget(e.target)||(mobileChatLayout&&!messages.contains(e.target))||Math.abs(e.deltaY)<=Math.abs(e.deltaX))return;
  if(e.deltaY)noteManualScroll(Math.sign(e.deltaY));
},{passive:true});
let chatTouch=null;
window.addEventListener('touchstart',e=>{
  chatTouch=!innerScrollTarget(e.target)&&(!mobileChatLayout||messages.contains(e.target))&&e.touches.length===1?e.touches[0].clientY:null;
},{passive:true});
window.addEventListener('touchmove',e=>{
  if(chatTouch===null||e.touches.length!==1){chatTouch=null;return;}
  const y=e.touches[0].clientY,delta=chatTouch-y;
  if(Math.abs(delta)>2){noteManualScroll(Math.sign(delta));chatTouch=y;}
},{passive:true});
for(const type of ['touchend','touchcancel'])window.addEventListener(type,()=>{chatTouch=null;},{passive:true});
window.addEventListener('pointerdown',e=>{
  if(e.pointerType==='mouse'&&(!mobileChatLayout||messages.contains(e.target))&&e.clientX>=(mobileChatLayout?messages.getBoundingClientRect().right:document.documentElement.clientWidth)-8&&!innerScrollTarget(e.target)){
    pauseFollow();noteManualScroll(0);
  }
},{passive:true});
window.addEventListener('pointermove',e=>{
  if(e.pointerType==='mouse'&&e.buttons===1&&(!mobileChatLayout||messages.contains(e.target))&&e.clientX>=(mobileChatLayout?messages.getBoundingClientRect().right:document.documentElement.clientWidth)-8&&!innerScrollTarget(e.target))noteManualScroll(0);
},{passive:true});
window.addEventListener('keydown',e=>{
  if(e.defaultPrevented||e.ctrlKey||e.metaKey||e.altKey||innerScrollTarget(e.target)||e.target?.isContentEditable)return;
  const up=['ArrowUp','PageUp','Home'].includes(e.key)||(e.key===' '&&e.shiftKey);
  const down=['ArrowDown','PageDown','End'].includes(e.key)||(e.key===' '&&!e.shiftKey&&!(e.target instanceof Element&&e.target.closest('button,a,summary')));
  if(!up&&!down)return;
  noteManualScroll(up?-1:1);
  if(mobileChatLayout){
    e.preventDefault();
    const amount=e.key==='Home'?-chatScroll.scrollHeight:e.key==='End'?chatScroll.scrollHeight:e.key.startsWith('Arrow')?48:Math.max(48,chatScroll.clientHeight*.9);
    chatScroll.scrollTop+=e.key==='Home'||e.key==='End'?amount:(up?-amount:amount);
  }
});
// Preserve the visible message (or its visible response block) across
// synchronous DOM changes, rather than an obsolete scrollTop.
function captureChatAnchor(){
  const top=chatScroll.scrollTop,edge=chatViewportTop();
  for(const turn of turns){
    for(const part of ['userBubble','userActions','reply','replyActions']){
      const node=turn[part];
      if(!node?.isConnected)continue;
      const rect=node.getBoundingClientRect();
      if(rect.height<=0||rect.bottom<=edge)continue;
      let child=node;
      if(part==='reply'&&rect.top<edge){
        for(const block of node.children){
          const r=block.getBoundingClientRect();
          if(r.height>0&&r.bottom>edge){child=block;break;}
        }
      }
      return {top,seq:turn.seq,part,node,child,y:child.getBoundingClientRect().top-edge,parentY:rect.top-edge};
    }
  }
  return {top};
}
function restoreChatAnchor(anchor){
  if(!anchor)return;
  const node=anchor.node?.isConnected?anchor.node:turns.find(t=>t.seq===anchor.seq)?.[anchor.part];
  if(!node?.isConnected){setChatTop(anchor.top);return;}
  const child=anchor.child?.isConnected&&node.contains(anchor.child)&&anchor.child.getBoundingClientRect().height>0?anchor.child:node;
  const y=child===anchor.child?anchor.y:anchor.parentY;
  setChatTop(chatScroll.scrollTop+child.getBoundingClientRect().top-chatViewportTop()-y);
}

const status = document.querySelector('.status');
const turns = [];
let editing = null;
const actionIcons = {
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
  edit: '<path d="m14 6 4 4M4 20l4.5-1 11-11a2.8 2.8 0 0 0-4-4l-11 11z"/>',
  retry: '<path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7"/>'
};
function actionButton(kind, title, callback) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'message-action action-' + kind;
  button.title = title;
  button.setAttribute('aria-label', title);
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">'+actionIcons[kind]+'</svg>';
  button.onclick = callback;
  return button;
}
async function copyMessage(button, value) {
  try {
    await copyToClipboard(value);
    button.classList.add('copied');
    button.title = 'Copied';
    setTimeout(() => {button.classList.remove('copied');button.title='Copy message';}, 1200);
  } catch (_) { button.title = 'Copy failed'; }
}
function updateTokenStats(turn){
  const label=turn.statsLabel;
  if(!label)return;
  const stats=turn.generation_stats;
  const running=turn.metricsRunning||turn.status==='pending';
  label.hidden=!stats;
  if(!stats){label.textContent='';label.title='';return;}
  // The first decode sample can have an unusually small elapsed time.
  // Wait for a useful sample without changing the measured cumulative rate.
  const now=performance.now();
  if(turn.firstMetricsAt==null)turn.firstMetricsAt=now;
  const enoughSamples=stats.tokens>=8&&Number(stats.decode_ms)>=3000&&now-turn.firstMetricsAt>=3000;
  const hasContext=Number.isInteger(stats.context_used)&&stats.context_used>=0&&Number.isInteger(stats.context_limit)&&stats.context_limit>0;
  const context=hasContext?' · '+Math.min(100,Math.floor(100*stats.context_used/stats.context_limit))+'% context':'';
  label.title=hasContext?stats.context_used.toLocaleString('en-US')+' / '+stats.context_limit.toLocaleString('en-US')+' context tokens':'';

  if(running&&!enoughSamples){
    label.textContent=stats.tokens.toLocaleString('en-US')+' tokens'+context;
    return;
  }
  if(running&&turn.lastMetricsPaint!=null&&now-turn.lastMetricsPaint<1000)return;
  turn.lastMetricsPaint=now;
  const average=Number(stats.average).toFixed(2);
  label.textContent=average+' tok/s · '+stats.tokens.toLocaleString('en-US')+' tokens'+context;
}
function actionBar(turn, role) {
  const bar = document.createElement('div');
  bar.className = 'message-actions ' + role + '-actions';
  const copy = actionButton('copy','Copy message', () => copyMessage(copy, role === 'user' ? turn.text :
    turn.html_edit&&turn.timeline ? copyableHtmlEdit(turn.answer,turn.timeline) : turn.answer));
  if (role === 'user') {
    bar.append(copy, actionButton('edit','Edit and resend', () => beginEdit(turn)));
  } else {
    copy.disabled = !turn.answer;
    bar.append(copy, actionButton('retry','Regenerate response', () => retryTurn(turn)));
    const stats=document.createElement('span');
    stats.className='generation-metrics';
    stats.title='Model decoding speed, including reasoning and tool tokens; excludes prompt processing.';
    stats.hidden=true;
    turn.statsLabel=stats;
    bar.append(stats);
    updateTokenStats(turn);
  }
  messages.append(bar);
  return bar;
}
function updateActions() {
  for (const button of messages.querySelectorAll('.action-edit,.action-retry')) button.disabled = busy || remotePending || !canSelectHtmlEdit();
  for (const button of messages.querySelectorAll('.edit-html-code')) button.disabled = !canSelectHtmlEdit();
  document.querySelector('.preview-repair').disabled = !canStartHtmlRepair();
}
function beginEdit(turn) {
  if (busy || remotePending || !ready || historyBusy || document.body.classList.contains('voice-active')) return;
  if (editing?.turn === turn) { editing.field.focus(); return; }
  cancelEdit();
  const bubble = turn.userBubble;
  const original = turn.userText;
  const editor = document.createElement('div');
  editor.className = 'inline-editor';
  const field = document.createElement('textarea');
  field.className = 'inline-edit-field';
  field.value = turn.text;
  field.rows = 1;
  field.setAttribute('aria-label','Edit message');
  const controls = document.createElement('div');
  controls.className = 'inline-edit-actions';
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.textContent = 'Cancel';
  const save = document.createElement('button');
  save.type = 'button';
  save.className = 'inline-edit-save';
  save.textContent = 'Send';
  function resize() {
    field.style.height = '0px';
    field.style.height = Math.max(32,Math.min(field.scrollHeight,240)) + 'px';
    save.disabled = !field.value.trim() && !(turn.files.length || turn.savedFiles?.length);
  }
  controls.append(cancel,save);
  editor.append(field,controls);
  original.hidden = true;
  bubble.classList.add('editing');
  bubble.prepend(editor);
  turn.userActions.hidden = true;
  editing = {turn,editor,field};
  cancel.onclick = () => cancelEdit();
  save.onclick = () => submitEdit();
  field.addEventListener('input',resize);
  field.addEventListener('keydown',e => {
    if(e.key === 'Escape') {e.preventDefault();cancelEdit();}
    if(e.key === 'Enter' && !e.shiftKey && !e.isComposing) {e.preventDefault();if(!save.disabled)submitEdit();}
  });
  resize();
  field.focus();
  field.setSelectionRange(field.value.length,field.value.length);
}
function cancelEdit() {
  if (!editing) return;
  const {turn,editor} = editing;
  editing = null;
  editor.remove();
  turn.userText.hidden = false;
  turn.userBubble.classList.remove('editing');
  turn.userActions.hidden = false;
}
async function submitEdit() {
  if (!editing || busy || remotePending || !ready || historyBusy) return;
  const {turn,field} = editing;
  const text = field.value.trim();
  if ((!text && !(turn.files.length || turn.savedFiles?.length)) || !confirmReplace(turn)) return;
  cancelEdit();
  truncateAfter(turn);
  turn.reply?.remove();
  turn.replyActions?.remove();
  turn.text = text;
  turn.userText.textContent = text;
  turn.content = null;
  turn.answer = '';
  await generate(turn,false);
}
function confirmReplace(turn) {
  const index = turns.indexOf(turn);
  return index >= 0 && (index === turns.length - 1 || window.confirm('This will replace the later messages in this conversation. Continue?'));
}
function truncateAfter(turn, include = false) {
  const index = turns.indexOf(turn);
  if(htmlEditTarget&&Number(htmlEditTarget.block_id.split(':')[0])>=turn.seq)setHtmlEditTarget(null);
  const removed = turns.splice(index + (include ? 0 : 1));
  for (const t of removed) {
    for (const node of [t.userBubble,t.userActions,t.reply,t.replyActions]) node?.remove();
  }
}
async function retryTurn(turn) {
  if (busy || remotePending || !ready || historyBusy || document.body.classList.contains('voice-active') || !confirmReplace(turn)) return;
  cancelEdit();
  truncateAfter(turn);
  turn.reply?.remove();
  turn.replyActions?.remove();
  turn.answer = '';
  await generate(turn, false);
}
let busy = false;
let ready = false;
let modelSleeping = false;
let modelUnconfigured = false;
let modelFilesMissing = false;
let serverInUse = false;
function bubble(role, value) {
  const node = document.createElement('div');
  node.className = 'message ' + role;
  node.textContent = value;
  messages.append(node);
  scheduleFollow();
  return node;
}
// Local voice status owns the notice while recording or transcribing.
let healthTimer=null, healthInFlight=false, healthRevision=0, healthRefreshPending=false;
window.quantruRefreshReasoning=function(){
  ++reasoningRequest;
  ++healthRevision;
  modelSyncPending=true;ready=false;
  reasoningCaps={native:[],supported:null,vision:null,audio:null,unlimited_default:true,model:null,revision:null};
  clearTimeout(healthTimer);
  renderIdleStatus();update();
  if(!healthInFlight)health();
};
function incompatibleAttachments(){
  const imageReference=activeTools().includes('image');
  if(reasoningCaps.vision===false&&!imageReference&&selectedFiles.some(f=>f.type.startsWith('image/')))return 'This model does not support image input. Remove the image or enable Image in Tools.';
  if(reasoningCaps.audio===false&&selectedFiles.some(f=>!isDocument(f)&&!f.type.startsWith('image/')))return 'This model does not support audio input. Remove the audio attachment.';
  return '';
}
function renderIdleStatus(){
  if(busy)return; // The active generation owns its own status.
  status.textContent=document.body.classList.contains('voice-active')||healthRefreshPending?''
    :modelChanging?'Switching model…'
    :remotePending?'Generation in progress…'
    :serverInUse?'Quantru is busy…'
    :modelUnconfigured?(modelFilesMissing?'Model files unavailable. Update their paths in llama.cpp settings.':'Choose a chat model in llama.cpp settings.')
    :modelSyncPending?'Checking model capabilities…':ready?incompatibleAttachments():'Loading model…';
}
function refreshHealthAfterVoice(){
  healthRevision++;
  healthRefreshPending=true;
  clearTimeout(healthTimer);
  renderIdleStatus();
  if(!healthInFlight)health();
}
async function health() {
  if(healthInFlight)return;
  healthInFlight=true;
  const revision=healthRevision;
  let nextReady=false,nextSleeping=false,nextUnconfigured=false,nextMissing=false,nextInUse=false;
  try {
    const response = await fetch('/api/health', {cache:'no-store'});
    const healthData=await response.json().catch(()=>({}));
    nextUnconfigured = response.ok && healthData.configured === false;
    nextMissing = Array.isArray(healthData.missing_model_files)&&healthData.missing_model_files.length>0;
    nextReady = response.ok && !nextUnconfigured;
    nextSleeping = nextReady && healthData.status === 'sleeping';
    nextInUse=healthData.status==='busy';
    const modelRevision=response.headers.get('X-Quantru-Model-Revision');
    if(modelRevision && modelRevision!==reasoningCaps.revision)modelSyncPending=true;
    if(revision===healthRevision&&modelSyncPending&&(nextReady||nextUnconfigured)){
      const verified=await refreshReasoning();
      if(revision===healthRevision&&verified)modelSyncPending=false;
      else if(modelSyncPending)nextReady=false;
    }
    // Compatibility with an older server during a running image request.
    if(!nextReady&&!healthData.status&&!mobileClient){
      const imageState=await fetch('/api/image/settings',{cache:'no-store'}).then(r=>r.json()).catch(()=>({}));
      nextInUse=imageState.loading===true;
    }
  } catch (_) { nextReady=false;nextSleeping=false;nextUnconfigured=false;nextMissing=false;nextInUse=false; }
  finally {
    healthInFlight=false;
    if(revision!==healthRevision){
      // Discard a response started before local voice processing ended.
      healthTimer=setTimeout(health,0);
    }else{
      ready=nextReady;modelSleeping=nextSleeping;modelUnconfigured=nextUnconfigured;
      modelFilesMissing=nextMissing;serverInUse=nextInUse;healthRefreshPending=false;
      healthTimer=setTimeout(health,1500);
      renderIdleStatus();
      update();
      // Capabilities are synchronized before exposing the ready state.
    }
  }
}
form.addEventListener('submit', async e => {
  e.preventDefault();
  if (busy) { if (e.submitter === send) stopGeneration(); return; }
  const text = input.value.trim();
  const incompatibility=incompatibleAttachments();
  if(incompatibility){status.textContent=incompatibility;return;}
  if ((!text && (htmlToolEnabled || !selectedFiles.length)) || !ready || modelChanging || modelSyncPending || !historyReady || historyBusy || remotePending || document.body.classList.contains('voice-active')) return;
  const turn = {text,files:selectedFiles.slice(),content:null,answer:'',html_edit:htmlToolEnabled,htmlTarget:htmlToolEnabled ? htmlEditTarget : null};
  cancelEdit();
  turns.push(turn);
  selectedFiles = [];
  input.value = '';
  resetDraftUndo();
  renderAttachments();
  await generate(turn, true);
});
async function generate(turn, addUser) {
  followLatest = true;
  turn.generated_image=false;
  turn.generation_stats=null;
  turn.firstMetricsAt=null;
  turn.lastMetricsPaint=null;
  turn.metricsRunning=true;
  const tools=activeTools().filter(name => name !== 'pencil');
  if (turn.html_edit) tools.push('pencil');
  busy = true;
  const request = new AbortController();
  activeRequest = request;
  activeShellId=tools.includes('shell')?newChatUUID():null;
  status.textContent = modelSleeping ? 'Loading model…' : '';
  const text = turn.text;
  const pending = turn.files;
  const selectedHtmlTarget = turn.htmlTarget;
  if (addUser) {
  const userBubble = bubble('user','');
  turn.userBubble = userBubble;
  turn.userText = document.createElement('div');
  turn.userText.className = 'user-text';
  turn.userText.textContent = text;
  userBubble.append(turn.userText);
  for (const f of pending) {
    if (f.type.startsWith('image/')) {
      const img = document.createElement('img');
      const url = URL.createObjectURL(f);
      img.src = url;
      img.alt = f.name;
      img.className = 'message-image';
      img.tabIndex = 0;
      img.setAttribute('role','button');
      img.onclick = () => openPreview(f);
      img.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openPreview(f); } };
      img.onload = () => URL.revokeObjectURL(url);
      img.onerror = () => URL.revokeObjectURL(url);
      userBubble.append(img);
    } else {
      const label = document.createElement('div');
      label.className = 'message-file';
      label.textContent = f.name;
      userBubble.append(label);
    }
  }
  turn.userActions = actionBar(turn,'user');
  }
  update();
  const reply = bubble('assistant','…');
  turn.reply = reply;
  reply.classList.add('streaming');
  let outcome='complete',persisted=false,sawDone=false,htmlEditVersion=null;
  const record={answer:'',thinking:'',timeline:[],shell_runs:[],shell_drafts:{},status:'pending',generated_image:false};
  initResponseTimeline(turn);
  renderResponseTimeline(turn,record,true);
  turn.replyActions=actionBar(turn,'assistant');
  updateActions();
  try {
    if (turn.content === null) turn.content = turn.saved ? await restoredContent(turn) : pending.length ? [...(text ? [{type:'text',text}] : []), ...await Promise.all(pending.map(mediaPart))] : text;
    await saveStart(turn);
    persisted=true;
    delete turn.htmlTarget;
    request.signal.throwIfAborted();
    const r = await fetch('/v1/chat/completions',{
      method:'POST', signal:request.signal, headers:{'Content-Type':'application/json'},
      body:JSON.stringify({archive:{chat:chatId,seq:turn.seq},stream:true,generation_id:turn.generationId,tool_modes:tools,shell_request_id:activeShellId,reasoning_level:reasoningCaps.supported===false?'default':reasoningLevel,model_revision:reasoningCaps.revision})
    });
    if (!r.ok) throw new Error((await r.json()).error?.message || 'Request failed');
    status.textContent = '';
    const reader = r.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const {done,value} = await reader.read();
      if (done) break;
      buffer += decoder.decode(value,{stream:true});
      const lines = buffer.split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const data = line.slice(6).trim();
        if (data === '[DONE]'){sawDone=true;continue;}
        const chunk=JSON.parse(data);
        applyResponseChunk(record,chunk);
        if(chunk.generation_stats){turn.generation_stats=chunk.generation_stats;updateTokenStats(turn);}
        if(chunk.shell_event){
          const event=chunk.shell_event;
          if(event.type==='writing')status.textContent='Writing command…';
          else if(event.type==='start')status.textContent=event.kind==='view_image'?'Viewing image…':event.kind==='view_all_images'?'Viewing images…':event.kind==='gallery_results'?'Reading gallery results…':'Running terminal command…';
          else if(event.type==='end')status.textContent='';
        }
        if(typeof chunk.image_status==='string')status.textContent=chunk.image_status;
        if(typeof chunk.web_status==='string')status.textContent=chunk.web_status;
        if(typeof chunk.html_edit_status==='string')status.textContent=chunk.html_edit_status;
        if(typeof chunk.html_edit_version==='string')htmlEditVersion=chunk.html_edit_version;
        turn.generated_image=record.generated_image;
        renderResponseTimeline(turn,record,true);
        const error=chunk.shell_error||chunk.image_error||chunk.error;
        if(error)throw new Error(typeof error==='object'?(error.message||'Generation failed'):error);
      }
    }
    if(!sawDone)throw new Error('Model stream ended before completion.');
    finishResponseRecord(record,'complete');
    renderResponseTimeline(turn,record,false);
  }catch(error){
    outcome=request.signal.aborted?'stopped':'error';
    finishResponseRecord(record,outcome,error.message);
    renderResponseTimeline(turn,record,false);
  } finally {
    turn.answer=record.answer;turn.thinking=record.thinking;turn.timeline=record.timeline;
    if(!persisted){
      if(addUser&&!turn.htmlTarget?.repair){input.value=[text,input.value].filter(Boolean).join('\n');selectedFiles=[...pending,...selectedFiles];setHtmlEditTarget(turn.htmlTarget);renderAttachments();}
      viewRevision=null;
      for(const n of [turn.userBubble,turn.userActions,turn.reply,turn.replyActions])n?.remove();
      const index=turns.indexOf(turn);if(index>=0)turns.splice(index,1);
      historyNote.textContent='Message was not saved. Conversation will synchronize.';
    }
    if(persisted)try{
      await saveFinish(turn,record.thinking,outcome,record.error);
      if(htmlEditVersion&&selectedHtmlTarget?.block_id&&htmlEditTarget===selectedHtmlTarget){
        setHtmlEditTarget({block_id:htmlEditVersion});
        renderAttachments();
      }
    }catch(e){historyNote.textContent='Could not save response: '+e.message;}
    const keepFollowing = followLatest;
    cancelFollow();
    status.textContent='';
    reply.classList.remove('streaming');
    turn.metricsRunning=false;
    if(persisted){turn.replyActions?.remove();turn.replyActions=actionBar(turn,'assistant');}
    activeRequest = null;
    activeShellId = null;
    busy = false;
    update();
    followLatest = keepFollowing;
    if(keepFollowing)scheduleFollow();
    if(turn.html_edit && persisted) {
      const diagnostic=record.timeline.find(item=>item.kind==='error'&&item.html_edit);
      if(diagnostic)showHtmlEditDiagnostic(turn,diagnostic);
    }
  }
}
const composerSizeObserver=new ResizeObserver(resizeComposer);
composerSizeObserver.observe(form);
composerSizeObserver.observe(form.querySelector('.actions'));
if(mobileChatLayout){
  let previousPaneHeight=messages.clientHeight;
  new ResizeObserver(()=>{
    const height=messages.clientHeight;
    if(height!==previousPaneHeight){
      previousPaneHeight=height;
      if(followLatest)scheduleFollow();
    }
  }).observe(messages);
}
window.addEventListener('resize',scheduleComposerViewport,{passive:true});
window.visualViewport?.addEventListener('resize',scheduleComposerViewport,{passive:true});
if(mobileChatLayout)window.visualViewport?.addEventListener('scroll',scheduleComposerViewport,{passive:true});
input.addEventListener('focus',scheduleComposerViewport);
input.addEventListener('blur',scheduleComposerViewport);
document.fonts?.ready.then(()=>{composerMeasureKey=null;resizeComposer();});
syncComposerViewport();
health();
update();
initHistory();
