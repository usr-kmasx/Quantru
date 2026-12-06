(() => {
  const md = window.markdownit({
    html: false, linkify: true, breaks: false, typographer: false,
    highlight(code, lang) {
      try {
        if (lang && hljs.getLanguage(lang)) return hljs.highlight(code,{language:lang,ignoreIllegals:true}).value;
      } catch (_) {}
      return md.utils.escapeHtml(code);
    }
  });
  if (typeof texmath === 'function' && window.katex) {
    md.use(texmath,{engine:katex,delimiters:['dollars','brackets'],katexOptions:{throwOnError:false,trust:false}});
  }
  // Never fetch model-generated image URLs automatically.
  md.renderer.rules.image = (tokens, i) => md.utils.escapeHtml(tokens[i].content || 'Image');
  const fence = md.renderer.rules.fence;
  function closedFence(token, lineCount) {
    // The token's source range includes an explicit closer, but its
    // content excludes it. During streaming require that line to have
    // ended so more text cannot turn it into part of the code.
    const [start,end]=token.map;
    return end<lineCount && token.content.endsWith('\n') &&
      end-start===token.content.split('\n').length+1;
  }
  window.copyableHtmlEdit=(answer,timeline)=>{
    const characters=Array.from(answer);
    return timeline.filter(item=>item.kind==='text').map(item=>{
      const text=characters.slice(item.start,item.end).join('');
      if(item.html_result)return text;
      const lines=text.split(/\r\n?|\n/);
      for(const token of md.parse(text,{}).reverse()){
        if(token.type==='fence' && /^(html|htm)(?:\s|$)/i.test(token.info.trim())){
          lines.splice(token.map[0],token.map[1]-token.map[0]);
        }
      }
      return lines.join('\n').trim();
    }).filter(Boolean).join('\n\n');
  };
  md.renderer.rules.fence = (tokens,i,options,env,self) => {
    const token=tokens[i];
    const lang=md.utils.escapeHtml(token.info.trim().split(/\s+/)[0] || 'text');
    const playable = /^(html|htm)$/i.test(lang);
    if (playable && env.codeTarget?.hideHtml) return '';
    const play = playable ? '<button type="button" class="play-code" title="Preview HTML" aria-label="Preview HTML"><svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M8 5v14l11-7z" fill="currentColor"/></svg></button>' : '';
    const target=env.codeTarget;
    const blockId=target?[target.seq,target.revision,target.segment,token.map[0]].join(':'):'';
    let edit = '';
    if (playable && token.content && target?.editable && (target.editable!=='closed' || closedFence(token,env.lineCount))) {
      edit = '<button type="button" class="edit-html-code" title="Edit HTML" aria-label="Edit HTML"><svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="m14 6 4 4M4 20l1-5L16 4a2.8 2.8 0 0 1 4 4L9 19l-5 1Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg></button>';
    }
    return '<div class="code-block"'+(blockId?' data-block-id="'+md.utils.escapeHtml(blockId)+'"':'')+'><div class="code-header"><span>'+lang+'</span><div class="code-actions">'+play+edit+'<button type="button" class="copy-code">Copy</button></div></div>'+fence(tokens,i,options,env,self)+'</div>';
  };
  const linkOpen=md.renderer.rules.link_open || ((tokens,i,options,env,self)=>self.renderToken(tokens,i,options));
  md.renderer.rules.link_open=(tokens,i,options,env,self)=>{
    tokens[i].attrSet('target','_blank');
    tokens[i].attrSet('rel','noopener noreferrer');
    return linkOpen(tokens,i,options,env,self);
  };
  // Reconcile streamed Markdown without replacing existing controls.
  function patchChildren(parent, next) {
    const incoming = Array.from(next.childNodes);
    for (let i = 0; i < incoming.length; i++) {
      const fresh = incoming[i];
      const old = parent.childNodes[i];
      if (!old) { parent.append(fresh.cloneNode(true)); continue; }
      if (old.isEqualNode(fresh)) continue;
      if (old.nodeType !== fresh.nodeType || old.nodeName !== fresh.nodeName || old.namespaceURI !== fresh.namespaceURI) {
        old.replaceWith(fresh.cloneNode(true));
        continue;
      }
      if (old.nodeType === Node.TEXT_NODE || old.nodeType === Node.COMMENT_NODE) {
        old.nodeValue = fresh.nodeValue;
        continue;
      }
      if (old.nodeType !== Node.ELEMENT_NODE) continue;
      for (const attr of Array.from(old.attributes)) {
        if (!fresh.hasAttribute(attr.name)) old.removeAttribute(attr.name);
      }
      for (const attr of Array.from(fresh.attributes)) {
        if (old.getAttribute(attr.name) !== attr.value) old.setAttribute(attr.name, attr.value);
      }
      if (old.matches('.copy-code') && fresh.matches('.copy-code')) continue;
      if (old.matches('input[type=checkbox]')) old.checked = fresh.checked;
      if (old.matches('pre code')) {
        if (old.innerHTML !== fresh.innerHTML) old.replaceChildren(...Array.from(fresh.childNodes, n => n.cloneNode(true)));
        continue;
      }
      patchChildren(old, fresh);
    }
    while (parent.childNodes.length > incoming.length) parent.lastChild.remove();
  }
  // Each code block follows its own output until the reader scrolls up.
  const codeScroll = new WeakMap();
  function trackCode(pre) {
    let state = codeScroll.get(pre);
    if (state) return state;
    state = {follow:true};
    const nearBottom = () => pre.scrollHeight - pre.clientHeight - pre.scrollTop <= 24;
    pre.addEventListener('scroll', () => {
      if (pre.clientHeight > 0) state.follow = nearBottom();
    }, {passive:true});
    pre.addEventListener('wheel', e => {
      if (e.deltaY < 0 && pre.scrollHeight > pre.clientHeight) state.follow = false;
    }, {passive:true});
    codeScroll.set(pre,state);
    return state;
  }
  // Fade only recent visible text ranges. CSS highlights leave the Markdown
  // DOM, selection, code highlighting and copy buttons structurally intact.
  const fadeDuration=180, fadeLimit=200;
  const fadeStates=new WeakMap(), activeFades=new Map();
  const fadeNames=['quantru-fade-1','quantru-fade-2','quantru-fade-3','quantru-fade-4'];
  const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
  let fadeTimer=0;
  function visibleText(root){
    const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
    const parts=[];let text='',n;
    while((n=walker.nextNode())){
      if(!n.nodeValue||(/^\s+$/.test(n.nodeValue)&&n.nodeValue.includes('\n'))||n.parentElement?.closest('button,.code-header,.katex,[aria-hidden="true"]'))continue;
      const start=text.length;text+=n.nodeValue;
      parts.push({node:n,start,end:text.length});
    }
    return {text,parts};
  }
  function paintFades(){
    fadeTimer=0;
    if(!window.Highlight||!CSS.highlights)return;
    const groups=fadeNames.map(()=>new Highlight());
    const now=performance.now();
    for(const [root,state] of activeFades){
      if(!root.isConnected||reducedMotion.matches){activeFades.delete(root);continue;}
      state.batches=state.batches.filter(batch=>now-batch.time<fadeDuration);
      if(!state.batches.length){activeFades.delete(root);continue;}
      for(const batch of state.batches){
        const group=groups[Math.min(3,Math.floor((now-batch.time)/fadeDuration*4))];
        for(const part of state.parts){
          const start=Math.max(part.start,batch.start),end=Math.min(part.end,batch.end);
          if(start>=end||!part.node.isConnected)continue;
          const range=new Range();
          range.setStart(part.node,start-part.start);
          range.setEnd(part.node,end-part.start);
          group.add(range);
        }
      }
    }
    for(let i=0;i<groups.length;i++){
      if(groups[i].size)CSS.highlights.set(fadeNames[i],groups[i]);
      else CSS.highlights.delete(fadeNames[i]);
    }
    if(activeFades.size)fadeTimer=setTimeout(paintFades,35);
  }
  function updateFade(root,final){
    if(!window.Highlight||!CSS.highlights||reducedMotion.matches)return;
    let state=fadeStates.get(root);
    if(final&&!state)return; // Loading saved history must never animate.
    const {text,parts}=visibleText(root);
    const previous=state?.text||'';
    if(!state){state={text:'',parts:[],batches:[]};fadeStates.set(root,state);}
    if(!text.startsWith(previous))state.batches=[];
    const now=performance.now();
    const start=Math.max(previous.length,text.length-fadeLimit);
    if(text.length>start)state.batches.push({start,end:text.length,time:now});
    state.text=text;state.parts=parts;
    if(state.batches.length)activeFades.set(root,state);
    if(fadeTimer)clearTimeout(fadeTimer);
    paintFades();
    if(final)fadeStates.delete(root);
  }
  const pending=new WeakMap();
  window.renderMarkdown=(node,source,final=false,afterRender,htmlTarget=null)=>{
    let job=pending.get(node);
    if(job){
      job.source=source;job.afterRender=afterRender;job.htmlTarget=htmlTarget;
      if(!final)return;
      clearTimeout(job.timer);
    }else job={source,afterRender,htmlTarget,timer:0};
    const draw=()=>{
      pending.delete(node);
      if(!node.isConnected)return;
      const source=job.source,afterRender=job.afterRender;
      const scrollAnchor=typeof captureChatAnchor==='function'&&!followLatest&&!historyBusy&&node.closest('.messages')&&node.getBoundingClientRect().top<chatViewportTop()+1?captureChatAnchor():null;
      node.classList.add('markdown');
      const next=document.createElement("div");
      const env={codeTarget:job.htmlTarget,lineCount:job.htmlTarget?.editable==='closed'?source.split(/\r\n?|\n/).length:0};
      next.innerHTML=DOMPurify.sanitize(md.render(source,env),{ADD_TAGS:['eq','eqn','eqno'],ADD_ATTR:['target','rel','aria-hidden'],FORBID_TAGS:['img','iframe','object','embed','form'],FORBID_ATTR:['src','srcset']});
      // GFM task boxes, rendered as non-editable indicators.
      for(const li of next.querySelectorAll('li')){
        const first=li.firstChild?.nodeType===3?li.firstChild:li.querySelector('p')?.firstChild;
        if(first?.nodeType!==3) continue;
        const m=first.textContent.match(/^\[([ xX])\]\s+/);
        if(!m) continue;
        first.textContent=first.textContent.slice(m[0].length);
        const check=document.createElement('input'); check.type='checkbox'; check.checked=m[1]!==' '; check.disabled=true;
        first.parentNode.insertBefore(check,first); li.classList.add('task-item');
      }
      const before = new Map();
      for (const pre of node.querySelectorAll('pre')) {
        const state = trackCode(pre);
        before.set(pre,{text:pre.textContent,top:pre.scrollTop,left:pre.scrollLeft,follow:state.follow});
      }
      patchChildren(node, next);
      updateFade(node,final);
      for (const pre of node.querySelectorAll('pre')) {
        const state = trackCode(pre);
        const previous = before.get(pre);
        if (previous && previous.text === pre.textContent) continue;
        if (previous) {
          state.follow = previous.follow;
          pre.scrollLeft = previous.left;
        }
        if (state.follow) pre.scrollTop = pre.scrollHeight;
        else if (previous) pre.scrollTop = previous.top;
      }
      if(scrollAnchor)restoreChatAnchor(scrollAnchor);
      if (afterRender) afterRender();
    };
    if(final) draw();
    else {
      // Coalesce incoming chunks without postponing rendering indefinitely
      // during scrolling or continuous token delivery.
      pending.set(node,job);
      job.timer=setTimeout(draw,80);
    }
  };
  const preview = document.querySelector('.html-preview');
  const stage = preview.querySelector('.preview-stage');
  const repairButton = preview.querySelector('.preview-repair');
  const runtimeReports = new Map();
  let previewRun = null;
  window.previewDiagnosticsFor = (chat, blockId) => runtimeReports.get(chat+'/'+blockId) || [];
  window.addEventListener('message', event => {
    const run=previewRun;
    const data=event.data;
    if (!run?.blockId || !preview.open || event.source!==run.frame.contentWindow || event.origin!=='null' ||
        data?.type!=='quantru-runtime-diagnostic' || data.token!==run.token ||
        typeof data.message!=='string' || !data.message.trim() || data.message.length>320) return;
    const key=run.chat+'/'+run.blockId;
    const reports=previewDiagnosticsFor(run.chat,run.blockId);
    if (reports.length>=12) return;
    const report={message:data.message.trim(),line:Number.isSafeInteger(data.line)&&data.line>0?data.line:null,
      column:Number.isSafeInteger(data.column)&&data.column>0?data.column:null};
    if (reports.some(item=>item.message===report.message&&item.line===report.line&&item.column===report.column))return;
    if (!runtimeReports.has(key)&&runtimeReports.size>=100)runtimeReports.delete(runtimeReports.keys().next().value);
    runtimeReports.set(key,[...reports,report]);
    // The fallback in saveStart also covers a Preview opened while its
    // validated block is visible but the response is still streaming.
    archiveRequest('/html-diagnostics',{chat:run.chat,block_id:run.blockId,diagnostics:[report]}).catch(()=>{});
  });
  // The sandbox forwards plain diagnostics through one bounded channel.
  function showRuntimeErrors(insertLine, insertColumn, metaLength, token, targetOrigin) {
    const inserted = metaLength + document.currentScript.outerHTML.length;
    let panel;
    let sent=0;
    const post=parent.postMessage.bind(parent);
    function report(message, line=null, column=null) {
      if (!panel) {
        panel = document.createElement('pre');
        panel.setAttribute('role','alert');
        panel.style.cssText = 'position:fixed;inset:auto 0 0;z-index:2147483647;margin:0;max-height:35vh;overflow:auto;padding:12px;background:#2c2020;color:#fff;white-space:pre-wrap;overflow-wrap:anywhere;font:13px monospace';
      }
      const location=line?' (line '+line+(column?', column '+column:'')+')':'';
      if (panel.textContent.length < 4000) panel.append(document.createTextNode(message+location+'\n'));
      (document.body || document.documentElement).append(panel);
      if (token&&sent<12) {
        sent++;
        post({type:'quantru-runtime-diagnostic',token,message:message.slice(0,320),line,column},targetOrigin);
      }
    }
    addEventListener('error', event => {
      if (!event.message) return;
      const line=event.filename===document.URL&&event.lineno?event.lineno:null;
      let column=line&&event.colno?event.colno:null;
      if (line===insertLine && column>=insertColumn+inserted) column-=inserted;
      report('JavaScript: '+event.message,line,column);
    });
    addEventListener('unhandledrejection', event => report('Unhandled promise rejection: '+(event.reason?.message ?? String(event.reason))));
  }
  window.openHTMLPreview = (source,blockId) => {
    repairButton.hidden = true;
    repairButton.onclick = null;
    stage.classList.remove('has-diagnostics');
    const frame = document.createElement('iframe');
    const token=blockId?newChatUUID():null;
    previewRun=blockId?{frame,blockId,chat:chatId,token}:null;
    frame.setAttribute('sandbox','allow-scripts');
    frame.setAttribute('referrerpolicy','no-referrer');
    frame.title = 'HTML preview';
    const policy = "default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; media-src data: blob:; connect-src 'none'; object-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none';";
    const offset = QuantruHTML.previewOffset(source);
    const preceding = source.slice(0,offset);
    const lines = preceding.split(/\r\n?|\n/);
    const meta = '<meta http-equiv="Content-Security-Policy" content="'+policy+'">';
    const runtime = showRuntimeErrors.toString().replace(/\r?\n\s*/g,' ');
    const argumentsJSON=JSON.stringify([lines.length,lines.at(-1).length+1,meta.length,token,location.origin]);
    const bootstrap = meta+'<script>('+runtime+').apply(null,'+argumentsJSON+');<\/script>';
    frame.srcdoc = preceding+bootstrap+source.slice(offset);
    stage.replaceChildren(frame);
    if (!preview.open) preview.showModal();
  };
  window.openHTMLDiagnostic = (message, repair) => {
    previewRun=null;
    const diagnostic = document.createElement('pre');
    diagnostic.className = 'preview-diagnostics';
    diagnostic.textContent = message;
    stage.classList.add('has-diagnostics');
    stage.replaceChildren(diagnostic);
    repairButton.hidden = !repair;
    repairButton.onclick = repair || null;
    repairButton.disabled = !repair || !canStartHtmlRepair();
    if (!preview.open) preview.showModal();
  };
  preview.querySelector('.preview-close').onclick = () => preview.close();
  preview.addEventListener('close', () => {
    if (!preview.open) {
      previewRun=null;
      stage.replaceChildren();
      repairButton.hidden = true;
      repairButton.onclick = null;
    }
  });
  document.addEventListener('click', e => {
    const play = e.target.closest('.play-code');
    if (play) {
      const block=play.closest('.code-block');
      const code=block.querySelector('pre code');
      if (code) openHTMLPreview(code.textContent,block.dataset.blockId);
      return;
    }
    const edit = e.target.closest('.edit-html-code');
    if (edit) {
      const id=edit.closest('.code-block').dataset.blockId;
      if (id) startHtmlEdit({block_id:id});
    }
  });
  document.addEventListener('click',async e=>{
    const button=e.target.closest('.copy-code');
    if(!button) return;
    const code=button.closest('.code-block').querySelector('pre code').textContent;
    try{
      await navigator.clipboard.writeText(code);
      button.textContent='Copied';
      setTimeout(()=>button.textContent='Copy',1200);
    } catch(_) { button.textContent='Copy failed'; }
  });
})();
