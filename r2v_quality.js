/* R2V whole-document quality editor; T2V's verified color codec is reused. */
(() => {
 const pending=new Map(), timers=new Map(), errors=new Map(), writing=new Map(), acknowledged=new Map();
 const region=document.createElement('div'); region.id='r2v-quality';region.hidden=true;
 region.innerHTML='<div id="quality-page" class="sec-input" data-sec="整篇质检稿" role="textbox" aria-multiline="true" aria-label="整篇 R2V 质检稿" contenteditable="true" spellcheck="false"></div><textarea id="quality-opinion" aria-label="质检意见" placeholder="记录本题质检意见、返修原因和需要核实的问题…" hidden></textarea><div class="quality-footer"><button id="quality-lock">锁定阅读</button><button id="quality-copy">复制整篇（带颜色）</button><span id="quality-status" role="status"></span><button id="quality-retry" hidden>重试保存</button></div>';
 $('sections-doc').after(region);const area=$('quality-page');let shown='',rendered='',locked=false;
 const recoveryKey=owner=>'r2v-quality-recovery:'+owner.folder+':'+owner.id;
 function initial(owner){if(owner.quality_document)return owner.quality_document;const text=owner.draft||owner.caption||owner.existing_caption||owner.machine||'';return {text,runs:text?[{text,color:'black'}]:[]};}
 function value(owner){const ack=acknowledged.get(owner.id);if(ack&&JSON.stringify(ack)===JSON.stringify(owner.quality_document))acknowledged.delete(owner.id);return pending.get(owner.id)?.document||acknowledged.get(owner.id)||initial(owner);}
 function status(){const id=current;$('quality-status').textContent=errors.has(id)?'保存失败：'+errors.get(id):pending.has(id)?(writing.has(id)?'保存中…':'待保存'):task().quality_document?'已保存':'尚未修改';$('quality-retry').hidden=!errors.has(id);}
 async function persist(id){
  if(writing.has(id)){await writing.get(id);if(pending.has(id))return persist(id);return;}
  const entry=pending.get(id);if(!entry)return;
  const promise=(async()=>{try{
   await api('save_quality_document',{task:id,document:entry.document});
   acknowledged.set(id,entry.document);const owner=tasks.find(item=>item.id===id);if(owner)owner.quality_document=entry.document;
   if(pending.get(id)===entry){pending.delete(id);localStorage.removeItem(entry.key);errors.delete(id);}
  }catch(error){errors.set(id,error.message);throw error;}finally{writing.delete(id);status();}})();
  writing.set(id,promise);status();return promise;
 }
 function stage(owner,doc){const entry={document:doc,key:recoveryKey(owner)};pending.set(owner.id,entry);errors.delete(owner.id);
  try{localStorage.setItem(entry.key,JSON.stringify(doc));}catch(_){}
  clearTimeout(timers.get(owner.id));timers.set(owner.id,setTimeout(()=>persist(owner.id).catch(()=>{}),450));status();}
 R2VRichText.bind(area);
 area.addEventListener('input',()=>{if(!shown||shown!==current)return;const doc={...value(task()),...R2VRichText.read(area)};rendered=JSON.stringify(doc);stage(task(),doc);});
 area.addEventListener('click',event=>{if(!locked&&!event.metaKey&&!event.ctrlKey)return;const selection=window.getSelection();if(!selection?.anchorNode||!area.contains(selection.anchorNode))return;const range=document.createRange();range.selectNodeContents(area);range.setEnd(selection.anchorNode,selection.anchorOffset);const matches=[...area.textContent.matchAll(/(?:第)?(\d+(?:\.\d+)?)(?:[-–]\d+(?:\.\d+)?)?秒/g)].filter(match=>match.index<=range.toString().length);if(matches.length)seek(Number(matches.at(-1)[1]));});
 $('quality-opinion').addEventListener('input',()=>{if(shown===current)stage(task(),{...value(task()),opinion:$('quality-opinion').value});});
 $('quality-lock').onclick=()=>{locked=!locked;area.contentEditable=String(!locked);$('quality-lock').textContent=locked?'解锁编辑':'锁定阅读';if(pending.has(current))persist(current).catch(()=>{});};
 $('quality-retry').onclick=()=>persist(current).catch(()=>{});
 $('quality-copy').onclick=async()=>{const owner=task(),doc=value(owner),button=$('quality-copy');button.disabled=true;try{const result=await api('copy_quality_document',{task:owner.id,document:doc,target:R2VRichText.getCopyTarget(),field:docMode==='quality_opinion'?'opinion':'document'});note(result.message||'整篇质检稿已复制（含文字颜色）');}catch(error){note('复制未完成：'+error.message);}finally{button.disabled=false;}};
 for(const holder of ['home-tabs','review-tabs']){const button=document.createElement('button');button.className='tab';button.dataset.doc='quality';button.textContent='质检稿';$(holder).append(button);const opinion=document.createElement('button');opinion.className='tab';opinion.dataset.doc='quality_opinion';opinion.textContent='质检意见';$(holder).append(opinion);}
 // v4.7.5：整理台默认交接机标；质检稿的默认编辑视图留给审核台。
 const previousDefault=defaultDocument;defaultDocument=owner=>owner.project==='t2v'?previousDefault(owner):(page==='review'?'quality':'machine');
 const previousRender=renderDocs;
 renderDocs=function(){
  $('t2v-controls').querySelector('.t2v-meta').hidden=false;previousRender();
  const owner=task(),r2v=owner.project!=='t2v',active=r2v&&['quality','quality_opinion'].includes(docMode),opinion=docMode==='quality_opinion';
  document.body.classList.toggle('r2v-quality-active',active);region.hidden=!active;
  for(const holder of ['home-tabs','review-tabs'])for(const tab of $(holder).querySelectorAll('[data-doc]')){
   if(['quality','quality_opinion'].includes(tab.dataset.doc))tab.hidden=!r2v;
   if(r2v&&tab.dataset.doc==='draft')tab.hidden=true;
   if(tab.dataset.doc==='caption')tab.textContent=r2v?'标注原稿':'已有 caption';
  }
  const nav=document.querySelector('.document-navigation');
  if(!active){if(nav)$('review-doc').after(nav);return;}editing=false;area.hidden=opinion;$('quality-opinion').hidden=!opinion;$('quality-lock').hidden=opinion;$('section-color-tools').hidden=opinion;$('quality-copy').textContent=opinion?'复制质检意见':'复制整篇（带颜色）';
  for(const id of ['review-doc','field','copy-review','edit-doc','sections-actions','sections-doc'])$(id).hidden=true;
  $('copy-review').parentElement.hidden=true;$('t2v-controls').hidden=false;$('section-color-tools').hidden=opinion;
  $('sections-chapters').hidden=true;$('t2v-controls').querySelector('.t2v-meta').hidden=true;
  if(nav){region.after(nav);nav.hidden=false;}
  requestAnimationFrame(()=>area.dispatchEvent(new Event('scroll')));
  if(shown!==owner.id){shown=owner.id;rendered='';area.scrollTop=0;
   try{const recovered=JSON.parse(localStorage.getItem(recoveryKey(owner))||'null');if(recovered&&typeof recovered.text==='string'&&Array.isArray(recovered.runs)&&recovered.runs.map(run=>run.text).join('')===recovered.text)stage(owner,recovered);}catch(_){}
  }
  const doc=value(owner),key=JSON.stringify(doc);
  if((rendered!==key&&document.activeElement!==area&&!pending.has(owner.id))||!rendered){R2VRichText.write(area,doc.text,doc.runs);rendered=key;}
  if(document.activeElement!==$('quality-opinion')&&$('quality-opinion').value!==(doc.opinion||''))$('quality-opinion').value=doc.opinion||'';
  $('home-doc').textContent=opinion?(doc.opinion||''):doc.text;$('copy-home').hidden=false;$('copy-home').textContent=opinion?'复制质检意见':'复制质检稿（带颜色）';status();
 };
 const homeCopy=$('copy-home').onclick;$('copy-home').onclick=event=>['quality','quality_opinion'].includes(docMode)?$('quality-copy').click():homeCopy?.(event);
 const previousApi=api;api=async function(action,data={}){if(['open_batch','import_task','exit_app','export_task'].includes(action)){for(const id of [...pending.keys()]){if(action==='export_task'&&id!==data.task)continue;clearTimeout(timers.get(id));await persist(id);}}return previousApi(action,data);};
 const previousChange=changeTask;changeTask=async function(id){const old=current;if(old!==id&&pending.has(old))persist(old).catch(()=>{});return previousChange(id);};
 // 供保存屏障调用：把当前所有待保存质检稿真正落盘，失败会抛出真实错误。
 window.__r2vQualityFlush=async function(onlyId){const ids=[...pending.keys()].filter(id=>!onlyId||id===onlyId);const results=[];for(const id of ids){clearTimeout(timers.get(id));results.push(await persist(id).catch(error=>{throw error;}));}return results.length;};
 window.__r2vQualityDirty=()=>[...pending.keys()];
 window.addEventListener('pagehide',()=>{for(const id of pending.keys())persist(id).catch(()=>{});});
 if(task().project!=='t2v'&&page==='review')docMode='quality';renderDocs();
})();
