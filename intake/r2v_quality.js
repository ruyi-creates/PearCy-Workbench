/* R2V whole-document quality editor; T2V's verified color codec is reused. */
(() => {
 const bases=new Map(),pending=new Map(), timers=new Map(), recoveryTimers=new Map(), errors=new Map(), writing=new Map(), acknowledged=new Map();
 const region=document.createElement('div'); region.id='r2v-quality';region.hidden=true;
 region.innerHTML='<div id="quality-page" class="sec-input" data-sec="整篇质检稿" role="textbox" aria-multiline="true" aria-label="整篇 R2V 质检稿" contenteditable="true" spellcheck="false"></div><textarea id="quality-opinion" aria-label="质检意见" placeholder="记录本题质检意见、返修原因和需要核实的问题…" hidden></textarea><div class="quality-footer"><button id="quality-lock" hidden>锁定阅读</button><button id="quality-copy">复制整篇（带颜色）</button><button type="button" id="quality-status" aria-label="查看质检稿历史"></button><button id="quality-retry" hidden>重试保存</button><button id="quality-force-save" type="button" hidden>以当前稿覆盖</button><button id="quality-reload-disk" type="button" hidden>重载磁盘稿</button></div>';
 $('sections-doc').after(region);const area=$('quality-page');let shown='',rendered='',locked=false;
 const opinionBox=$('quality-opinion');
 const composing=()=>!!(area.dataset.composing||opinionBox.dataset.composing);
 const recoveryKey=owner=>'r2v-quality-recovery:'+owner.folder+':'+owner.id;
 function initial(owner){if(owner.quality_document)return owner.quality_document;const text=owner.draft||owner.caption||owner.existing_caption||owner.machine||'';return {text,runs:text?[{text,color:'black'}]:[]};}
 function renderKey(doc){return JSON.stringify([doc.text,doc.runs.map(run=>[run.text,run.color])]);}
 // A poll is not an edit. After a local save, a late snapshot must not
 // replace the confirmed revision. Explicit restore/batch changes reset it.
 function value(owner){return pending.get(owner.id)?.document||acknowledged.get(owner.id)||initial(owner);}
 function liveDocument(){
  const owner=task();
  const saved=value(owner);
  if(!shown||shown!==owner.id||owner.project==='t2v'||!rendered)return saved;
  const {text,runs}=R2VRichText.flattenFrom(area.childNodes,area);
  return {text,runs,opinion:$('quality-opinion').value};
 }
 function isConflictError(msg){return /磁盘稿已变化/.test(String(msg||''));}
 function isT2VOpinionActive(){const owner=task();return !!(owner&&owner.project==='t2v'&&docMode==='markc');}
 function captureOpinionOnly(){
  if(composing())return;
  const owner=task();
  if(!owner||owner.id!==current||owner.project==='t2v')return;
  const saved=value(owner);
  if(opinionBox.value===(saved.opinion||''))return;
  stage(owner,{...saved,opinion:opinionBox.value});
 }
 function capture(){
  if(isT2VOpinionActive())return;
  if(!shown||shown!==current||!rendered||composing()||region.hidden)return;
  const owner=task(),doc=liveDocument(),key=renderKey(doc);
  if(key===rendered && doc.opinion===(value(owner).opinion||''))return;
  rendered=key;
  stage(owner,doc);
 }
 window.__r2vAcceptRestore=(id,doc)=>{
  bases.set(id,doc);acknowledged.set(id,doc);errors.delete(id);
  if(id===shown){rendered='';renderDocs();}
 };
 function status(){const id=current,err=errors.get(id),conflict=isConflictError(err),st=$('quality-status');st.textContent=errors.has(id)?'保存失败：'+err:pending.has(id)?(writing.has(id)?'保存中…':'待保存'):(task().quality_document||acknowledged.has(id))?'✓ 已保存':'未修改';st.title=errors.has(id)?err:'点击查看或恢复历史版本';st.classList.toggle('is-error',errors.has(id));$('quality-retry').hidden=!errors.has(id);$('quality-force-save').hidden=!conflict;$('quality-reload-disk').hidden=!conflict;}
 window.__r2vQualityCurrentText=()=>{const owner=task();if(!owner||owner.project==='t2v')return '';return (!region.hidden&&shown===owner.id&&rendered)?liveDocument().text:(value(owner)?.text||'');};
 async function persist(id){
  if(writing.has(id)){await writing.get(id);if(pending.has(id))return persist(id);return;}
  const entry=pending.get(id);if(!entry)return;
  const promise=(async()=>{try{
   const payload={task:id,document:entry.document,initial:entry.initial,restore:entry.restore};
   if(!entry.restore && bases.has(id))payload.expected=bases.get(id);
   await api('save_quality_document',payload);
   bases.set(id,entry.document);acknowledged.set(id,entry.document);
   if(pending.get(id)===entry){clearTimeout(recoveryTimers.get(id));recoveryTimers.delete(id);pending.delete(id);localStorage.removeItem(entry.key);errors.delete(id);}
  }catch(error){errors.set(id,error.message);throw error;}finally{writing.delete(id);status();}})();
  writing.set(id,promise);status();return promise;
 }
 function flushRecoveryStorage(id){
  clearTimeout(recoveryTimers.get(id));recoveryTimers.delete(id);
  const entry=pending.get(id);if(!entry)return;
  try{localStorage.setItem(entry.key,JSON.stringify(entry.document));}catch(_){}
 }
 function stage(owner,doc,restore=false){const entry={document:doc,key:recoveryKey(owner),restore,
   initial:owner.quality_document || acknowledged.has(owner.id) ? undefined : initial(owner)};pending.set(owner.id,entry);errors.delete(owner.id);
  clearTimeout(recoveryTimers.get(owner.id));recoveryTimers.set(owner.id,setTimeout(()=>flushRecoveryStorage(owner.id),75));
  clearTimeout(timers.get(owner.id));timers.set(owner.id,setTimeout(()=>persist(owner.id).catch(()=>{}),450));status();}
 R2VRichText.bind(area);
 area.addEventListener('input',e=>{if(!e.isComposing)capture();});
 area.addEventListener('compositionend',()=>{capture();queueMicrotask(capture);});
 area.addEventListener('blur',capture);
 area.addEventListener('click',event=>{if(!locked&&!event.metaKey&&!event.ctrlKey)return;const selection=window.getSelection();if(!selection?.anchorNode||!area.contains(selection.anchorNode))return;const range=document.createRange();range.selectNodeContents(area);range.setEnd(selection.anchorNode,selection.anchorOffset);const matches=[...area.textContent.matchAll(/(?:第)?(\d+(?:\.\d+)?)(?:[-–]\d+(?:\.\d+)?)?秒/g)].filter(match=>match.index<=range.toString().length);if(matches.length)seek(Number(matches.at(-1)[1]));});
 function handleOpinionInput(){
  window.__pearcySyncOpinionCount?.();
  if(isT2VOpinionActive()){
   window.R2VT2VWorkMode?.onStickyOpinionInput?.(opinionBox.value);
   return;
  }
  if(region.hidden)captureOpinionOnly();
  else capture();
 }
 opinionBox.addEventListener('compositionstart',()=>{opinionBox.dataset.composing='1';});
 opinionBox.addEventListener('compositionend',()=>{
  delete opinionBox.dataset.composing;
  handleOpinionInput();
  queueMicrotask(handleOpinionInput);
 });
 opinionBox.addEventListener('input',event=>{if(!event.isComposing)handleOpinionInput();else window.__pearcySyncOpinionCount?.();});
 opinionBox.addEventListener('blur',handleOpinionInput);
 $('quality-lock').onclick=()=>{locked=!locked;area.contentEditable=String(!locked);$('quality-lock').textContent=locked?'解锁编辑':'锁定阅读';if(pending.has(current))persist(current).catch(()=>{});};
 $('quality-retry').onclick=()=>persist(current).catch(()=>{});
 async function forceSave(id=current){
  const owner=id===current?task():tasks.find(t=>t.id===id);
  if(!owner)return;
  const doc=id===current&&!region.hidden&&rendered?liveDocument():value(owner);
  stage(owner,doc,true);
  clearTimeout(timers.get(id));
  await persist(id);
  note('已以当前稿覆盖保存，原磁盘稿已存入历史');
 }
 async function reloadDisk(id=current){
  const owner=id===current?task():tasks.find(t=>t.id===id);
  clearTimeout(timers.get(id));timers.delete(id);
  clearTimeout(recoveryTimers.get(id));recoveryTimers.delete(id);
  pending.delete(id);acknowledged.delete(id);bases.delete(id);errors.delete(id);
  if(owner){try{localStorage.removeItem(recoveryKey(owner));}catch(_){}}
  if(id===shown)rendered='';
  status();
  if(typeof reload==='function')await reload();
  renderDocs();
  note('已重载磁盘稿');
 }
 $('quality-force-save').onclick=()=>forceSave(current).catch(error=>note('覆盖失败：'+error.message));
 $('quality-reload-disk').onclick=()=>reloadDisk(current).catch(error=>note('重载失败：'+error.message));
 window.__r2vQualityForceSave=forceSave;
 window.__r2vQualityReloadDisk=reloadDisk;
 window.__r2vQualityHasConflict=(id=current)=>isConflictError(errors.get(id));
 $('quality-copy').onclick=async()=>{if(composing()){note('请先完成输入法选词，再复制');return;}
  capture();
  const owner=task(),doc=liveDocument(),button=$('quality-copy');button.disabled=true;try{
   await window.__r2vQualityFlush(owner.id);
   if(current!==owner.id||composing()||renderKey(doc)!==renderKey(liveDocument())||
      renderKey(doc)!==renderKey(value(owner))||doc.opinion!==liveDocument().opinion||
      doc.runs.map(r=>r.text).join('')!==doc.text)
    throw Error('正文、字色或意见发生变化，请核对后重新复制');
   const result=await api('copy_quality_document',{task:owner.id,document:doc,target:R2VRichText.getCopyTarget(),field:docMode==='quality_opinion'?'opinion':'document'});note(result.message||'整篇质检稿已复制（含文字颜色）');}catch(error){note('复制未完成：'+error.message);}finally{button.disabled=false;}};
 const sideCopy=document.createElement('button');
 sideCopy.textContent='复制意见';
 sideCopy.id='copy-side-opinion';
 $('quality-copy').after(sideCopy);
 sideCopy.onclick=async()=>{
  if(composing()){note('请先完成输入法选词');return;}
  handleOpinionInput();
  sideCopy.disabled=true;
  try{
   const owner=task();
   const doc=isT2VOpinionActive()?{...(owner.quality_document||{text:'',runs:[]}),opinion:opinionBox.value}:liveDocument();
   await api('copy_quality_document',{task:current,document:doc,field:'opinion'});
   note('质检意见已复制');
  }catch(error){note('意见复制失败：'+error.message);}
  finally{sideCopy.disabled=false;}
 };
 const highlightName='pearcy-playing-paragraph';
 let markedRange=null;
 let followEnabled=false, manualReadingUntil=0;
 const deferFollow=()=>{manualReadingUntil=Date.now()+5000;};
 area.addEventListener('wheel',deferFollow,{passive:true});
 area.addEventListener('pointerdown',deferFollow,{passive:true});
 const followToggle=document.createElement('button');
 followToggle.type='button';
 followToggle.textContent='文稿跟随：关';
 followToggle.setAttribute('aria-pressed','false');
 document.querySelector('#more .menulist').append(followToggle);
 followToggle.onclick=()=>{
  followEnabled=!followEnabled;
  followToggle.textContent='文稿跟随：'+(followEnabled?'开':'关');
  followToggle.setAttribute('aria-pressed',String(followEnabled));
  $('more').open=false;
 };
 function clearParagraph(){
  window.CSS?.highlights?.delete(highlightName);
  markedRange=null;
 }
 function timestamps(text){
  return window.R2VTimestampRules?.timestampDiagnostics(text).events || [];
 }
 document.addEventListener('timeupdate', event=>{
  if(!window.CSS?.highlights || !window.Highlight || event.target!==target() ||
     page!=='review' || area.hidden || region.hidden || !historyPanel.hidden || !originalPanel.hidden){
   if(markedRange)clearParagraph();
   return;
  }
  const flat=R2VRichText.read(area);
  const events=timestamps(flat.text);
  const ordered=events.every((item,index)=>!index||item.seconds>events[index-1].seconds);
  const currentTime=event.target.currentTime;
  const active=ordered ? events.findLast(item=>item.seconds<=currentTime) : null;
  if(!active){clearParagraph();return;}
  const next=events[events.indexOf(active)+1];
  const start=Math.max(active.start,flat.text.lastIndexOf('\n',active.start-1)+1);
  const lineEnd=flat.text.indexOf('\n',active.end);
  const end=Math.min(next?.start??flat.text.length,lineEnd<0?flat.text.length:lineEnd);
  if(markedRange?.flat===flat && markedRange.start===start && markedRange.end===end)return;
  const range=R2VTimestampRules.offsetToRange(area,start,end,flat);
  if(!range){clearParagraph();return;}
  CSS.highlights.set(highlightName,new Highlight(range));
  markedRange={flat,start,end};
  const selection=window.getSelection();
  if(followEnabled && Date.now()>manualReadingUntil && document.activeElement!==area &&
     !area.dataset.composing && selection?.isCollapsed && !event.target.paused){
   const line=range.getBoundingClientRect(), box=area.getBoundingClientRect();
   if(line.top<box.top || line.bottom>box.bottom){
    area.scrollTop+=line.top-box.top-box.height*.25;
   }
  }
 },true);
 area.addEventListener('input',clearParagraph);
 window.R2VQualityContextItems=(editor, range)=>{
  if(editor!==area || shown!==current)return [];
  const id=current;
  const selection=range?.toString().trim();
  const items = [];
  if(editor.isContentEditable && Number.isFinite(target()?.duration)){
   items.push(['插入当前视频时间',()=>{
    if(current===id && Number.isFinite(target()?.duration) && !editor.dataset.composing)
     R2VRichText.insertText(editor,'第'+Math.floor(target().currentTime)+'秒，');
   }]);
  }
  if(selection){
   const prefix=document.createRange();
   prefix.selectNodeContents(area);
   prefix.setEnd(range.startContainer,range.startOffset);
   const textBefore=prefix.toString();
   const lineBefore=textBefore.split('\n').at(-1);
   const exact=timestamps(lineBefore+selection).at(0);
   const time=target()?.currentTime;
   const summary=exact?'第'+exact.seconds+'秒':
    Number.isFinite(time)?'第'+Math.floor(time)+'秒（视频当前位置）':'时间待确认';
   items.push(['追加到质检意见',()=>{
    if(current!==id)return;
    const currentDraft=value(task());
    const opinion=[currentDraft.opinion,summary+'\n原文：'+selection+'\n问题：'].filter(Boolean).join('\n\n');
    stage(task(),{...currentDraft,opinion});
    $('quality-opinion').value=opinion;
    window.__pearcyOpenOpinionSticky?.({focusEnd:true});
    note('已追加到质检意见');
   }]);
  }
  return items;
 };
 const originalPanel=document.createElement('div');
 originalPanel.className='quality-original';
 originalPanel.hidden=true;
 originalPanel.setAttribute('aria-label','按住 W 临时查看');
 region.append(originalPanel);
 let heldCode=null;
 function closeOriginal(){heldCode=null;originalPanel.hidden=true;originalPanel.replaceChildren();}
 window.addEventListener('keydown',event=>{
  if(!window.pearOriginalKey?.(event)||event.key==null||event.metaKey||event.ctrlKey||event.altKey||event.shiftKey||event.target?.isContentEditable||event.target?.closest?.('input,textarea,select,dialog')||window.R2VImmersivePreview?.isOn()||event.isComposing||area.dataset.composing||region.hidden||area.hidden||page!=='review')return;
  event.preventDefault();
  if(event.repeat||!historyPanel.hidden)return;
  heldCode=event.code;
  const owner=task();
  const heading=document.createElement('strong');
  const body=document.createElement('div');
  heading.textContent=owner.caption?'标注原稿 · 松开 W 返回':'机标稿 · 松开 W 返回';
  body.textContent=owner.caption||owner.machine||'当前任务没有可查看的原稿';
  originalPanel.replaceChildren(heading,body);
  originalPanel.hidden=false;
  clearParagraph();
  const range=Math.max(1,area.scrollHeight-area.clientHeight);
  originalPanel.scrollTop=area.scrollTop/range*(originalPanel.scrollHeight-originalPanel.clientHeight);
 },true);
 window.addEventListener('keyup',event=>{if(window.pearOriginalKey?.(event)||event.code===heldCode)closeOriginal();},true);
 window.addEventListener('blur',closeOriginal);
 document.addEventListener('pearcy-page-change',closeOriginal);
 const historyPanel=document.createElement('section');
 historyPanel.className='quality-history';
 historyPanel.hidden=true;
 historyPanel.setAttribute('aria-label','质检稿历史');
 region.append(historyPanel);
 function closeHistory(){clearParagraph();historyPanel.hidden=true;historyPanel.replaceChildren();}
 $('quality-status').onclick=async()=>{
  if (!historyPanel.hidden) {closeHistory();return;}
  const id=current;
  try {
   const result=await api('quality_versions',{task:id});
   if(id!==current || region.hidden)return;
   const entries=JSON.parse(result.message);
   const header=document.createElement('div');
   const choices=document.createElement('select');
   choices.setAttribute('aria-label','历史版本');
   const close=document.createElement('button');
   close.textContent='返回质检稿';
   close.onclick=closeHistory;
   const restore=document.createElement('button');
   restore.textContent='恢复此版本';
   restore.disabled=!entries.length;
   const preview=document.createElement('div');
   preview.className='quality-history-preview';
   const change=document.createElement('small');
   for(const [index, entry] of entries.entries()) {
    const option=document.createElement('option');
    option.value=String(index);
    option.textContent=new Date(entry.time*1000).toLocaleString();
    choices.append(option);
   }
   function renderVersion(){
    const doc=entries[Number(choices.value)]?.document;
    if(!doc){preview.textContent='当前任务暂无历史版本';return;}
    R2VRichText.write(preview,doc.text,doc.runs);
    const live=value(task());
    change.textContent='历史 '+doc.text.length+' 字 · 当前 '+live.text.length+' 字 · '+
     (renderKey(doc)===renderKey(live)?'正文和字色相同':'正文或字色有变化');
   }
   choices.onchange=renderVersion;
   restore.onclick=async()=>{
    const entry=entries[Number(choices.value)];
    if(!entry || current!==id)return;
    restore.disabled=true;
    try {
     await window.__r2vQualityFlush(id);
     if(current!==id||composing()||pending.has(id))return;
     stage(task(),entry.document,true);
     rendered='';
     closeHistory();
     renderDocs();
     await persist(id);
     note('已恢复质检稿，恢复前版本已存入历史');
    }catch(error){note('恢复未完成：'+error.message);}
    finally{restore.disabled=false;}
   };
   header.append(choices,restore,close);
   historyPanel.replaceChildren(header,change,preview);
   clearParagraph();
   historyPanel.hidden=false;
   renderVersion();
  }catch(error){note('无法读取历史：'+error.message);}
 };
 document.addEventListener('pearcy-page-change',closeHistory);
 document.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||historyPanel.hidden)return;
  event.preventDefault();event.stopImmediatePropagation();closeHistory();
 },true);
 for(const holder of ['home-tabs','review-tabs']){const button=document.createElement('button');button.className='tab';button.dataset.doc='quality';button.textContent='质检稿';$(holder).append(button);}
 // v4.7.5：整理台默认交接机标；质检稿的默认编辑视图留给审核台。
 const previousDefault=defaultDocument;defaultDocument=owner=>owner.project==='t2v'?previousDefault(owner):(page==='review'?'quality':'machine');
 const previousRender=renderDocs;
 renderDocs=function(){
  $('t2v-controls').querySelector('.t2v-meta').hidden=false;previousRender();
  const owner=task(),r2v=owner.project!=='t2v';
  if(r2v&&docMode==='quality_opinion'){docMode='quality';queueMicrotask(()=>window.__pearcyOpenOpinionSticky?.());}
  const active=r2v&&docMode==='quality',opinion=false;
  document.body.classList.toggle('r2v-quality-active',active);region.hidden=!active;
  for(const holder of ['home-tabs','review-tabs'])for(const tab of $(holder).querySelectorAll('[data-doc]')){
   if(tab.dataset.doc==='quality')tab.hidden=!r2v;
   if(tab.dataset.doc==='quality_opinion')tab.hidden=true;
   if(r2v&&tab.dataset.doc==='draft')tab.hidden=true;
   if(tab.dataset.doc==='caption')tab.textContent=r2v?'标注原稿':'已有 caption';
  }
  const nav=document.querySelector('.document-navigation');
  followToggle.hidden=!active||opinion;
  if(r2v){
   const r2vDoc=value(owner);
   if(!composing()&&document.activeElement!==opinionBox&&opinionBox.value!==(r2vDoc.opinion||''))opinionBox.value=r2vDoc.opinion||'';
   window.__pearcySyncOpinionCount?.();
  }
  if(!active){closeHistory();closeOriginal();if(current&&pending.has(current)){clearTimeout(timers.get(current));persist(current).catch(()=>{});}if(nav)$('review-doc').after(nav);return;}editing=false;
  area.hidden=false;
  $('quality-lock').hidden=true;$('section-color-tools').hidden=opinion;$('quality-copy').textContent=opinion?'复制质检意见':'复制整篇（带颜色）';
  for(const id of ['review-doc','field','copy-review','edit-doc','sections-actions','sections-doc'])$(id).hidden=true;
  $('copy-review').parentElement.hidden=true;$('t2v-controls').hidden=false;$('section-color-tools').hidden=opinion;
  $('sections-chapters').hidden=true;$('t2v-controls').querySelector('.t2v-meta').hidden=true;
  if(nav){region.after(nav);nav.hidden=true;}
  requestAnimationFrame(()=>area.dispatchEvent(new Event('scroll')));
  if(!bases.has(owner.id))bases.set(owner.id,owner.quality_document||null);
  if(shown!==owner.id){closeHistory();closeOriginal();shown=owner.id;rendered='';area.scrollTop=0;
   try{const recovered=JSON.parse(localStorage.getItem(recoveryKey(owner))||'null');if(!pending.has(owner.id)&&!acknowledged.has(owner.id)&&recovered&&typeof recovered.text==='string'&&Array.isArray(recovered.runs)&&recovered.runs.map(run=>run.text).join('')===recovered.text){
    const disk=initial(owner);
    if((renderKey(recovered)!==renderKey(disk)||(recovered.opinion||'')!==(disk.opinion||''))&&
       confirm('发现与已保存稿不同的本地草稿。是否恢复本地草稿？取消将继续使用已保存稿。'))stage(owner,recovered,true);
   }}catch(_){}
  }
  const doc=value(owner),key=renderKey(doc);
  if(!pending.has(owner.id)&&!acknowledged.has(owner.id)&&!composing()&&document.activeElement!==area)
   bases.set(owner.id,owner.quality_document||null);
  if((rendered!==key&&!composing()&&document.activeElement!==area&&!pending.has(owner.id))||!rendered){R2VRichText.write(area,doc.text,doc.runs);rendered=key;}
  if(!composing()&&document.activeElement!==$('quality-opinion')&&$('quality-opinion').value!==(doc.opinion||''))$('quality-opinion').value=doc.opinion||'';
  window.__pearcySyncOpinionCount?.();
  $('home-doc').textContent=opinion?(doc.opinion||''):doc.text;$('copy-home').hidden=false;$('copy-home').textContent=opinion?'复制质检意见':'复制质检稿（带颜色）';status();
 };
 const homeCopy=$('copy-home').onclick;$('copy-home').onclick=event=>['quality','quality_opinion'].includes(docMode)?$('quality-copy').click():homeCopy?.(event);
 const previousApi=api;api=async function(action,data={}){if(['open_batch','import_task','exit_app','export_task'].includes(action)){for(const id of [...pending.keys()]){if(action==='export_task'&&id!==data.task)continue;clearTimeout(timers.get(id));await persist(id);}}const result=await previousApi(action,data);
  if(action==='open_batch'||action==='import_task'){bases.clear();acknowledged.clear();shown='';rendered='';}
  return result;};
 const previousChange=changeTask;changeTask=async function(id){const old=current;if(old!==id){
   try{await window.__r2vQualityFlush(old);}catch(error){note(error.message);return;}
  }return previousChange(id);};
 // 供保存屏障调用：把当前所有待保存质检稿真正落盘，失败会抛出真实错误。
 window.__r2vQualityFlush=async function(onlyId){
  if(!onlyId||onlyId===shown){
   if(composing())throw Error('请先完成输入法选词');
   capture();
  }
  let count=0;
  for(;;){
   const ids=[...pending.keys()].filter(id=>!onlyId||id===onlyId);
   if(!ids.length)return count;
   for(const id of ids){
    clearTimeout(timers.get(id));
    await persist(id);
    count++;
   }
   if(composing())throw Error('请先完成输入法选词');
  }};
 window.__r2vQualityDirty=()=>[...pending.keys()];
 window.addEventListener('pagehide',()=>{for(const id of pending.keys()){flushRecoveryStorage(id);persist(id).catch(()=>{});}});
 if(task().project!=='t2v'&&page==='review')docMode='quality';renderDocs();
})();
