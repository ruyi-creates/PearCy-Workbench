/* Real desktop bridge. Native actions are acknowledged only after the Tk main thread completes. */
const BASE=location.pathname,delay=ms=>new Promise(r=>setTimeout(r,ms));
async function clientFetch(url,options={},timeout=5000){const abort=new AbortController(),timer=setTimeout(()=>abort.abort(),timeout);try{return await fetch(url,{...options,signal:abort.signal})}finally{clearTimeout(timer)}}
let snapshot={},revision=null,pollBusy=false,queueRequested=false,ingesting=false,persisting=new Map(),dirtyDrafts=new Map(),dirtyMarks=new Map(),dirtySections=new Map(),saveTimers=new Map(),mediaKey='',refKey='',lastSelection=null;
async function api(action,data={}){
 const changesBatch = action === 'open_batch' || action === 'import_task';
 if (changesBatch) {
  if (sectionNavigationBusy) throw Error('正在打开批次');
  sectionNavigationBusy = true;
  syncSectionStatus();
 }
 try {
  if (changesBatch) await flushSections();
  else if (action === 'export_task') await flushSections(data.task);
  return await requestAction(action, data);
 } finally {
  if (changesBatch) {
   sectionNavigationBusy = false;
   syncSectionStatus();
  }
 }
}
async function requestAction(action,data){
 const response=await clientFetch(BASE+'action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...data})});
 if(!response.ok)throw Error('操作未提交（'+response.status+'）');const ticket=await response.json();
 const deadline=Date.now()+(['ingest','export_task','import_task','import_local_asset'].includes(action)?180000:action==='generate_sections'?120000:30000);
 while(Date.now()<deadline){await delay(150);const reply=await clientFetch(BASE+'result/'+ticket.id);if(!reply.ok)throw Error('客户端连接中断');const result=await reply.json();if(result.pending)continue;if(!result.ok)throw Error(result.message||'操作失败');return result;}
 throw Error('操作仍未返回，请检查客户端状态');
}
async function run(action,data={}){try{return await api(action,data)}catch(e){note(e.message);throw e}}
function mediaURL(a){return BASE+'file/'+a.fileId+'?v='+encodeURIComponent(a.version||'')}
function assetKey(a){return a?[a.fileId,a.version,a.size].join(':'):''}
/* 下载阶段（复核 DL-01）：识别/启动/落盘是三个不同阶段，界面必须始终分清。
   全部完成只由磁盘文件真实存在且非空（服务端 ready）确认，不能由按钮点击或 ingest 返回确认。*/
function downloadPhase(t, busy){
 const total=t.total||0, ready=t.ready||0;
 const failed=(t.assets||[]).filter(a=>a.status_code==='failed'||a.status_code==='missing');
 if(total&&ready===total)return 'completed';
 if(failed.length&&failed.length===total)return 'failed';
 if(failed.length)return 'partial_failed';
 if(busy)return 'downloading';
 if(ready>0)return 'partial';
 return 'identified';
}
const PHASE_LABEL={identified:'已识别 · 等待下载',queued:'等待下载',downloading:'下载中',
 partial:'部分下载',partial_failed:'部分失败',failed:'下载失败',completed:'全部完成'};
/* 真实错误摘要：逐素材列出失败原因，绝不把「未下载」笼统归为网络或用户问题。 */
function downloadDiagnosis(t){
 const failed=(t.assets||[]).filter(a=>!a.ready&&!a.skipped&&(a.error||['failed','missing'].includes(a.status_code)));
 if(!failed.length)return t.phase==='completed'?'全部素材已落盘且非空':'等待下载或下载中';
 return failed.map(a=>(a.label||a.role||'素材')+'：'+(a.error||a.status_code||'未知原因')).join('；');
}
/* 可导出的诊断摘要：动作链路（action）→ start 返回/异常（start_response）→
   worker 是否创建/存活/退出及错误，再逐素材给状态。不含粘贴正文与素材链接。 */
function downloadDiagnosticSummary(){
 const worker=snapshot.worker||null;
 return JSON.stringify({
  generated_at:new Date().toISOString(),
  download_state:snapshot.download_state||'',download_message:snapshot.download_message||'',
  download_dir:snapshot.download_dir||'',busy:!!snapshot.busy,parsing:!!snapshot.parsing,
  action:snapshot.last_action||snapshot.start_response||null,
  start_response:snapshot.start_response||null,
  worker,
  ui:{page,current,docMode,tasks:tasks.length,ingesting},
  tasks:tasks.map(t=>({row:t.row,id:t.id,phase:t.phase,ready:t.ready,total:t.total,
   diagnosis:downloadDiagnosis(t),
   assets:(t.assets||[]).map(a=>({id:a.id,role:a.role,label:a.label,ready:a.ready,
    status:a.status||'',status_code:a.status_code||'',error:a.error||'',skipped:!!a.skipped}))})),
 },null,2);
}
function normalize(t){return {...t,name:t.sample,row:String(t.row??(t.display||t.sample||'未编号')),sourceRow:t.row,caption:t.existing_caption||'',at:t.view?.position||0,duration:t.duration??null,marks:(t.markers||[]).map(m=>({...m,at:m.time})),phase:downloadPhase(t,!!snapshot.busy),progress:t.total?Math.floor(100*t.ready/t.total):0,assets:t.assets.map(a=>({...a,role:a.role==='target_video'?'target':a.role==='reference_video'?'video':a.role==='reference_audio'?'audio':a.role==='reference_image'?'image':a.role,file:a.ready,url:a.ready?mediaURL(a):null}))};}
async function reload(){if(pollBusy)return;pollBusy=true;try{const r=await clientFetch(BASE+'state');if(!r.ok)throw Error('连接中断');const next=await r.json();snapshot=next;if(revision!==next.revision){revision=next.revision;const before=task(),oldId=current,oldTarget=assetKey(before.assets.find(a=>a.role==='target'));const previous=new Map(tasks.map(t=>[t.id,t]));tasks=next.tasks.map(normalize);for(const t of tasks){const old=previous.get(t.id);if(old){t.at=assetKey(t.assets.find(x=>x.role==='target'))===assetKey(old.assets.find(x=>x.role==='target'))?old.at:t.at;if(assetKey(t.assets.find(a=>a.role==='target'))===assetKey(old.assets.find(a=>a.role==='target')))t.duration=t.duration??old.duration;}if(dirtyDrafts.has(t.id))t.draft=dirtyDrafts.get(t.id);if(dirtyMarks.has(t.id))t.marks=dirtyMarks.get(t.id);if(t.project==='t2v')mergeSectionSnapshot(t);}
 if(!tasks.some(t=>t.id===current)){current=next.selected||tasks[0]?.id||null;docMode=defaultDocument(task());}
 if(current!==oldId){selection=new Set(task().assets.map((_,i)=>i));reference=-1;mediaKey='';refKey='';}
 const fresh=task(),newTarget=assetKey(fresh.assets.find(a=>a.role==='target'));renderTasks();const scroll=$('home-doc').scrollTop;renderHome();$('home-doc').scrollTop=scroll;
 if(page==='review'){if(current!==oldId||oldTarget!==newTarget)renderReview(true);else {renderReview(false);if(reference>=0){const a=fresh.assets[reference];if(a&&assetKey(a)!==refKey){mountMedia($('reference-stage'),a);refKey=assetKey(a)}}}}
 if(queueRequested&&!next.busy&&!next.parsing){queueRequested=false;if(tasks.some(t=>t.assets.some(a=>!a.ready&&!a.skipped)))api('start').then(reload).catch(e=>note(e.message));}
 probeDurations();}
 $('status').textContent=snapshot.download_message||'已连接';updateQueueControl();
 }catch(e){$('status').textContent='连接失败 · '+e.message}finally{pollBusy=false}}
function updateQueueControl(){
 let stop=$('queue-stop');if(!stop){stop=document.createElement('button');stop.id='queue-stop';stop.className='btn';$('status').after(stop);stop.onclick=async()=>{queueRequested=false;stop.disabled=true;try{await run('stop')}catch(e){}finally{stop.disabled=false;reload()}}}
 stop.hidden=!snapshot.busy;stop.textContent=snapshot.download_state==='stopping'?'停止中…':'停止抓取';stop.disabled=snapshot.download_state==='stopping';
 let diag=$('download-diagnostics');if(!diag){diag=document.createElement('button');diag.id='download-diagnostics';diag.className='btn';stop.after(diag);diag.textContent='导出诊断';diag.onclick=()=>{
  try{const blob=new Blob([downloadDiagnosticSummary()],{type:'application/json;charset=utf-8'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='pearcy-download-diagnostics.json';a.click();URL.revokeObjectURL(url);note('下载诊断摘要已导出');}catch(e){note('导出失败：'+e.message)}
 }}
}
function renderTasks(){ $('task-count').textContent=tasks.length+' 题';$('tasks').replaceChildren();for(const t of tasks){const n=document.createElement('div');n.className='task'+(t.id===current?' sel':'');n.tabIndex=0;n.setAttribute('role','button');n.setAttribute('aria-label','任务 '+t.row);const ready=t.phase==='completed';const label=PHASE_LABEL[t.phase]||'等待下载';const status=ready?'✓ '+label:t.phase==='downloading'?label+' '+t.ready+'/'+t.total:label;const cls=ready?'ok':(['failed','partial_failed'].includes(t.phase)?'fail':'wait');n.innerHTML='<span class="tno '+(t.row.length>3?'long':'')+'">'+esc(t.row)+'</span>'+categoryBadge(t)+'<div class="tmeta"><div class="tname">'+esc(t.name)+'</div><div class="tsub">'+t.ready+'/'+t.total+' 项素材 · '+esc(R2VClassification.classifyTask(t.duration,t.assets).label)+'</div></div><div class="inline-state"><span class="st '+cls+'" title="'+esc(downloadDiagnosis(t))+'">'+esc(status)+'</span></div>';
 if(!ready&&!snapshot.busy){const retry=document.createElement('button');retry.textContent='重试';retry.onclick=async e=>{e.stopPropagation();try{await run('start');await reload()}catch(e){}};n.querySelector('.inline-state').append(retry)}
 n.onclick=()=>changeTask(t.id);n.onkeydown=e=>{if(e.key==='Enter')changeTask(t.id)};n.oncontextmenu=e=>{e.preventDefault();context(e,[['修改编号 / 备注',()=>editRow(t)],['打开本题文件夹',()=>run('locate',{task:t.id}).catch(()=>{})],['导出本题任务包',()=>run('export_task',{task:t.id}).catch(()=>{})]])};$('tasks').append(n)} }
/* 切题必须整体退出媒体放大链路：沉浸预览（真实 video 被搬到放大层）、参考单独放大、
   旧放大态快照与缩放/拖动全部归零，否则 target() 会继续指向上一题的节点（复核 MEDIA-01）。*/
function resetMediaView(){
 window.R2VImmersivePreview?.exit?.();
 window.R2VMediaTools?.closeFocus?.();
 overlaySnapshot=null;
 document.body.classList.remove('media-overlay','expanded-media','immersive-preview','focus-media');
 const button=document.getElementById('expand');
 if(button){button.textContent='放大画面';button.setAttribute('aria-pressed','false')}
}
async function changeTask(id){if(id===current)return;window.R2VImport?.clearProgress?.();if(editing)saveEdit();const old=task();if(old.project==='t2v')flushSections(old.id).catch(error=>note(error.message));old.at=target()?.currentTime??old.at;savePosition(old);target()?.pause();resetMediaView();current=id;selection=new Set(task().assets.map((_,i)=>i));reference=-1;refKey='';$('reference-stage').querySelectorAll('video,audio').forEach(v=>v.pause());$('reference-stage').replaceChildren();$('reference-viewer').hidden=true;$('viewers').classList.remove('compare');docMode=defaultDocument(task());undo=[];renderTasks();renderHome();renderReview(page==='review');api('select',{task:id}).catch(e=>note(e.message));}
const originalRenderHome=renderHome;renderHome=function(){originalRenderHome();if(!current){$('material-title').textContent='素材单元';$('home-doc').textContent='粘贴任务并填写编号，开始抓取。'}document.querySelectorAll('#assets .mat').forEach((node,i)=>{const a=task().assets[i];node.querySelector('.msize').textContent=a.status||'待下载';node.querySelector('.role').textContent=a.label;node.oncontextmenu=e=>{e.preventDefault();context(e,[['复制此素材文件',()=>copyFiles([i])],['复制所选素材',()=>copyFiles()],['定位下载文件',()=>run('locate_asset',{task:current,asset:a.id}).catch(()=>{})],['用系统打开',()=>run('system_open',{task:current,asset:a.id}).catch(()=>{})],['查看素材',()=>openAsset(i)],['复制素材代号',()=>copyText(a.label)],['复制文件路径',()=>run('asset_text',{task:current,asset:a.id,field:'path'}).catch(()=>{})],['复制原链接',()=>run('asset_text',{task:current,asset:a.id,field:'url'}).catch(()=>{})],['重下此项',()=>run('retry_asset',{task:current,asset:a.id}).then(reload).catch(()=>{})]])};});};
async function copyFiles(indices=[...selection]){const t=task();const selectedAssets=indices.map(i=>t.assets[i]).filter(Boolean);if(!selectedAssets.length)return note('请勾选素材');if(selectedAssets.some(a=>!a.ready))return note('所选素材尚未全部下载，请先抓取或只选已下载项');const button=$('copy-assets');button.disabled=true;try{await api('copy_files',{task:t.id,assets:selectedAssets.map(a=>a.id)});note('素材文件已复制，请到聊天框粘贴')}catch(e){note(e.message)}finally{syncSelection()}}
$('copy-assets').onclick=()=>copyFiles();
function editRow(t){
 const source=t.sourceRow!==undefined?t.sourceRow:typeof t.row==='number'?t.row:null;
 const display=t.display===(t.sample||t.name)?'':t.display||'';
 showDialog('<h2>补填 / 修改行号</h2><p class="identity-hint">行号留空时以样本 ID 显示。修改后仍对应原题素材、稿件和时间点。</p><label>原表行号<input id="new-row" inputmode="numeric" maxlength="8" placeholder="例如 65" value="'+esc(source??'')+'"></label><label>备注（可选）<input id="identity-display" maxlength="100" placeholder="例如 返修 / A组" value="'+esc(display)+'"></label><p class="identity-hint" id="identity-sync-note">'+esc(t.row_sync_note||'下载期间先保存行号，文件处理结束后自动同步文件夹。')+'</p><div class="error-line" id="row-error" role="alert"></div><div class="buttons"><button class="btn" id="row-cancel">取消</button><button class="btn yellow" id="row-save">保存行号</button></div>',()=>{
  $('row-cancel').onclick=hideDialog;
  $('row-save').onclick=async()=>{if($('row-save').disabled)return;const row=$('new-row').value.trim(),display=$('identity-display').value.trim();$('row-save').disabled=true;$('row-error').textContent='';try{const result=await api('set_identity',{task:t.id,row,display});hideDialog();await reload();note(result.message||'行号已保存，两处列表已同步')}catch(e){$('row-error').textContent=e.message}finally{if($('row-save'))$('row-save').disabled=false}};
  for(const id of ['new-row','identity-display'])$(id).onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();$('row-save').click()}};
 });
}
const rescanLabel=document.createElement('label');rescanLabel.innerHTML='<input id="rescan-mode" type="checkbox"> 同时带入已有 caption';$('more').querySelector('.menulist').append(rescanLabel);
$('grab').onclick=async()=>{if(ingesting)return;const submitted=$('paste').value,rows=$('rows').value;if(!submitted.trim())return $('input-error').textContent='请先粘贴任务内容';if(!rows.trim())return $('input-error').textContent='请填写本批编号';ingesting=true;$('grab').disabled=true;$('grab').textContent='识别中…';$('input-error').textContent='';try{await api('ingest',{text:submitted,rows,mode:$('rescan-mode')?.checked?'rescan':'normal'});if($('paste').value===submitted&&$('rows').value===rows){$('paste').value='';$('rows').value=''}queueRequested=true;await reload();if(!snapshot.busy&&!snapshot.parsing){queueRequested=false;await api('start')}note('任务已加入，可继续粘贴下一批')}catch(e){$('input-error').textContent=e.message}finally{ingesting=false;$('grab').disabled=false;$('grab').textContent='开始抓取'}};
$('more').onclick=async e=>{const button=e.target.closest('[data-action]');if(!button)return;$('more').open=false;const action=button.dataset.action;if(action==='original'&&task().project==='t2v')return note('本题无原始指令');if(action==='original'){try{await api('copy_text',{task:current,field:'original'});note('原始指令已复制')}catch(e){note(e.message)}return}
 if(action==='choose_dir'||action==='open_batch'){try{
  if(!window.pywebview?.api?.pick_directory)throw Error('当前客户端不支持目录选择，请升级到 4.9.0 修订版');
  note(action==='choose_dir'?'请选择下载目录…':'请选择已有批次目录…');
  const path=await window.pywebview.api.pick_directory();
  if(!path){note('已取消选择');return;}
  await api(action,{task:current,path});await reload();
  note(action==='choose_dir'?'下载目录已更新':'已打开所选批次');
 }catch(err){note(err.message||'操作未完成')}return}
 try{if(action==='exit_app'&&(dirtyDrafts.size||dirtyMarks.size||dirtySections.size||editing)){note('请先锁定稿件，等待保存后退出');return;}await api(action,{task:current});if(action==='exit_app'){document.body.textContent='客户端已退出，可以关闭本窗口。';return;}await reload()}catch(e){note(e.message)}};
let draftTimer=null;function scheduleDraft(){const t=task();dirtyDrafts.set(t.id,t.draft);clearTimeout(draftTimer);draftTimer=setTimeout(()=>persistDraft(t.id,t.draft),500)}
async function persistDraft(id,text){return serialSave('draft:'+id,async()=>{await api('save_draft',{task:id,text});if(dirtyDrafts.get(id)===text)dirtyDrafts.delete(id);});}
function serialSave(key,fn){const p=(persisting.get(key)||Promise.resolve()).catch(()=>{}).then(fn);persisting.set(key,p);p.then(()=>{if(persisting.get(key)===p)persisting.delete(key)},e=>{note('保存失败，页面保留待保存内容：'+e.message)});return p}
function saveEdit(){
 const t=task();
 if(editing&&t.id){dirtyDrafts.set(t.id,t.draft);persistDraft(t.id,t.draft);}
 editing=false;renderDocs();
}
const renderLockedDocs=renderDocs;
let renderedDocKey=null;
renderDocs=function(){
 const key=JSON.stringify([current,docMode,task()[docMode]||'',task().machine,
  task().mark_c_sections,task().ai_draft,
  task().assets.find(a=>a.role==='target')?.ready,
  (docMode==='sections'||docMode==='markc')?[sectionValues(task()),sectionRuns(task())]:null]);
 for(const id of ['home-doc','review-doc'])$(id).classList.toggle('editing-doc',editing);
 if(editing)renderedDocKey=null;
 else if(renderedDocKey!==key){
  const scrolls=['home-doc','review-doc'].map(id=>$(id).scrollTop);
  renderLockedDocs();
  ['home-doc','review-doc'].forEach((id,i)=>{$(id).scrollTop=scrolls[i];});
  renderedDocKey=key;
 }
 for(const id of ['edit-doc']){
  $(id).textContent=editing?'锁定并保存':'解锁编辑';
  $(id).disabled=!current;
  $(id).hidden=task().project==='t2v';
 }
};
function toggleDraftEdit(){
 if(!current)return;
 if(editing){saveEdit();return;}
 docMode='draft';renderDocs();editing=true;
 for(const id of ['home-doc','review-doc']){
  const editor=document.createElement('textarea');
  editor.setAttribute('aria-label','核对稿编辑');
  editor.value=task().draft||'';
  editor.style.cssText='width:100%;height:100%;min-height:0;box-sizing:border-box';
  editor.placeholder='粘贴或编辑核对稿，完成后点击锁定并保存';
  editor.oninput=()=>{
   task().draft=editor.value;
   for(const other of ['home-doc','review-doc']){
    const peer=$(other).querySelector('textarea');
    if(peer&&peer!==editor)peer.value=editor.value;
   }
   fitDraftEditors();scheduleDraft();
  };
  $(id).replaceChildren(editor);
 }
 $('field').disabled=true;
 renderDocs();
 fitDraftEditors();$(page==='home'?'home-doc':'review-doc').querySelector('textarea').focus();
}
$('edit-doc').onclick=toggleDraftEdit;

function persistMarks(){const t=task(),marks=structuredClone(t.marks);dirtyMarks.set(t.id,marks);serialSave('marks:'+t.id,async()=>{await api('save_markers',{task:t.id,markers:marks.map(m=>{const {at,...rest}=m;return {...rest,time:at}})});if(dirtyMarks.get(t.id)===marks)dirtyMarks.delete(t.id)});}
function savePosition(t=task()){const a=t.assets.find(x=>x.role==='target');if(t.id&&a)api('save_view',{task:t.id,view:{position:t.at||0,mediaKey:assetKey(a)}}).catch(e=>note('播放位置未保存：'+e.message));}
const seenFrames=new WeakMap();function visibleTime(v){return v.paused||v.seeking?v.currentTime:(seenFrames.get(v)??v.currentTime)}
function mountMedia(host,a,isTarget=false){host.querySelectorAll('video,audio').forEach(v=>{v.pause();v.removeAttribute('src');v.load()});host.replaceChildren();if(!a?.ready){const empty=document.createElement('div');empty.className='placeholder';empty.textContent=a?'素材尚未下载':'选择任务后显示素材';host.append(empty);return}const owner=task(),key=assetKey(a),node=document.createElement(a.role==='image'?'img':a.role==='audio'?'audio':'video');node.src=a.url;if(a.role==='image'){node.alt=a.label;node.onclick=()=>{$('large-image').src=a.url;$('image-layer').hidden=false};}else{node.preload='metadata';node.playsInline=true;node.controls=false;node.draggable=false;node.addEventListener('error',()=>note('播放失败，可右键素材用系统打开'));if(isTarget){mediaKey=key;const frame=(now,meta)=>{seenFrames.set(node,meta.mediaTime);if(node.isConnected)node.requestVideoFrameCallback(frame)};if(node.requestVideoFrameCallback)node.requestVideoFrameCallback(frame);node.onloadedmetadata=()=>{if(owner.id!==current||mediaKey!==key)return;if(owner.view?.mediaKey&&owner.view.mediaKey!==key)owner.at=0;node.currentTime=Math.min(owner.at||0,Math.max(0,node.duration-.001));owner.duration=node.duration;syncPlayer();renderMarks();};for(const k of ['loadeddata','durationchange','canplay','timeupdate','seeked','play','pause','ended'])node.addEventListener(k,()=>{syncPlayer();if(k==='pause'||k==='ended'||(k==='seeked'&&!$('seek').dataset.scrubbing&&!$('fine-seek').dataset.scrubbing))savePosition(task())});node.onclick=togglePlay;}else{refKey=key;for(const k of ['loadedmetadata','timeupdate','seeked','play','pause'])node.addEventListener(k,syncReference);node.onclick=toggleRef;}}host.append(node);}
// Use explicit pointer tracking so WebKit's range drag and custom capture do not compete.
function bindScrubber(rail, getMedia) {
 let drag = null;
 let frame = 0;
 function commit(media, at) {
  if (!media || media !== getMedia() || !Number.isFinite(media.duration)) return;
  media.pause();
  media.currentTime = Math.max(0, Math.min(at, media.duration));
 }
 function sample(event) {
  const rect = rail.getBoundingClientRect();
  const min = Number(rail.min), max = Number(rail.max);
  const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left - 7) / Math.max(1, rect.width - 14)));
  rail.value = min + fraction * (max - min);
  drag.at = Number(rail.value);
 }
 function finish(event, finalPosition = false) {
  if (!drag || (event?.pointerId != null && event.pointerId !== drag.id)) return;
  if (finalPosition) sample(event);
  const {media, at, id} = drag;
  drag = null;
  cancelAnimationFrame(frame);
  frame = 0;
  commit(media, at);
  // v4.7.5: remember the exact final scrub position so a digit key pressed
  // immediately after release marks the settled frame, not an in-flight seek.
  window.__lastScrub = {rail:rail.id, at, ts:performance.now()};
  delete rail.dataset.scrubbing;
  if (rail.hasPointerCapture(id)) rail.releasePointerCapture(id);
 }
 rail.onpointerdown = event => {
  if (event.button !== 0 || !event.isPrimary || rail.disabled) return;
  const media = getMedia();
  if (!media || !Number.isFinite(media.duration)) return;
  event.preventDefault();
  rail.focus({preventScroll:true});
  drag = {media, id:event.pointerId, at:media.currentTime};
  rail.dataset.scrubbing = 'true';
  if (media === target()) stopLoop(false);
  media.pause();
  try { rail.setPointerCapture(event.pointerId); } catch (_) { /* continue through window listeners */ }
  sample(event);
 };
 function moveScrubber(event) {
  if (drag?.id !== event.pointerId) return;
  if (!(event.buttons & 1)) { finish(event); return; }
  sample(event);
  if (!frame) frame = requestAnimationFrame(() => {
   frame = 0;
   if (drag && !drag.media.seeking) commit(drag.media, drag.at);
  });
 };
 rail.onpointermove = moveScrubber;
 window.addEventListener('pointermove', event => { if (event.target !== rail) moveScrubber(event); }, true);
 rail.onpointerup = event => finish(event, true);
 rail.onpointercancel = event => finish(event);
 rail.onlostpointercapture = event => finish(event);
 window.addEventListener('pointerup', event => finish(event, true));
 window.addEventListener('blur', () => finish());
 rail.oncontextmenu = event => { event.preventDefault(); finish(); };
 rail.oninput = () => { if (!drag) commit(getMedia(), Number(rail.value)); };
 rail.onchange = null;
 rail.addEventListener('keydown', event => { if (event.key.startsWith('Arrow')) event.stopPropagation(); });
}
for (const [id, getMedia] of [['seek',target],['fine-seek',target],
 ['ref-seek',()=>$('reference-stage').querySelector('video,audio')]]) bindScrubber($(id),getMedia);
$('undo-mark').onclick=()=>{const before=structuredClone(task().marks);task().marks=undo;undo=before;renderMarks();persistMarks()};
window.addEventListener('keydown',e=>{if(page==='review'&&!textEditing(e.target)&&!e.isComposing&&!e.defaultPrevented&&!scrubbing()&&e.ctrlKey&&e.key==='z'){e.preventDefault();$('undo-mark').click()}});
window.addEventListener('beforeunload',e=>{savePosition();if(dirtyDrafts.size||dirtyMarks.size||dirtySections.size||editing){e.preventDefault();e.returnValue=''}});
// All ready target files are measured serially, even if the task has never been opened.
let probing=false;const probed=new Set();async function probeDurations(){if(probing)return;probing=true;try{for(const t of tasks){const a=t.assets.find(x=>x.role==='target'&&x.ready);if(!a)continue;const key=t.id+':'+assetKey(a);if(t.duration!=null||probed.has(key))continue;probed.add(key);await new Promise(resolve=>{const v=document.createElement('video');let timer;const done=()=>{clearTimeout(timer);v.removeAttribute('src');v.load();resolve()};v.preload='metadata';v.onloadedmetadata=async()=>{const d=v.duration;if(Number.isFinite(d)&&d>0){try{await api('save_duration',{task:t.id,asset:a.id,fileId:a.fileId,version:a.version,size:a.size,duration:d});const currentTask=tasks.find(x=>x.id===t.id);if(currentTask&&assetKey(currentTask.assets.find(x=>x.role==='target'))===assetKey(a)){currentTask.duration=d;renderTasks()}}catch(e){probed.delete(key);note('时长未保存：'+e.message)}}done()};v.onerror=done;timer=setTimeout(done,15000);v.src=a.url;});}}finally{probing=false}}
renderTasks();renderHome();renderReview(false);reload();setInterval(reload,850);

function fitDraftEditors(){
 // The editor owns one fixed-height scroll surface; no height reset while typing.
}

const originalSetPage=setPage;
setPage=function(next){originalSetPage(next);document.body.classList.toggle('review-mode',next==='review');requestAnimationFrame(fitDraftEditors);};
const reviewTaskSelect=document.createElement('select');
reviewTaskSelect.className='review-task-select';reviewTaskSelect.setAttribute('aria-label','切换审核任务');
$('review-title').after(reviewTaskSelect);
reviewTaskSelect.onchange=()=>changeTask(reviewTaskSelect.value);
const renderTaskList=renderTasks;
renderTasks=function(){
 renderTaskList();reviewTaskSelect.replaceChildren();
 for(const t of tasks){const o=document.createElement('option');o.value=t.id;o.textContent=t.row+' · '+t.name;o.selected=t.id===current;reviewTaskSelect.append(o);}
};
window.addEventListener('resize',fitDraftEditors);
renderTasks();

// Review navigation and independent media clocks.
const taskRail=document.createElement('nav');taskRail.className='review-task-rail';taskRail.setAttribute('aria-label','审核任务');$('review').prepend(taskRail);
const drawTaskRail=renderTasks;
renderTasks=function(){drawTaskRail();taskRail.replaceChildren();for(const t of tasks){const b=document.createElement('button');b.className=t.id===current?'current':'';const title=document.createElement('strong');title.textContent=t.row;const detail=document.createElement('small');detail.textContent=t.name;const state=document.createElement('small');state.textContent=t.ready+'/'+t.total+' 素材'+(dirtyDrafts.has(t.id)?' · 待保存':'');const badge=document.createElement('span');badge.innerHTML=categoryBadge(t);b.append(title,badge,detail,state);b.onclick=()=>changeTask(t.id);taskRail.append(b);}};
const railToggle = document.createElement('button');
railToggle.type = 'button';
railToggle.id = 'review-rail-toggle';
railToggle.setAttribute('aria-controls', 'review-task-list');
taskRail.id = 'review-task-list';
document.querySelector('.head-btns').prepend(railToggle);
railToggle.hidden = true;
function setRailCompact(compact) {
 $('review').classList.toggle('compact-rail', compact);
 taskRail.hidden = compact;
 railToggle.textContent = compact ? '展开任务列表' : '收起任务列表';
 railToggle.setAttribute('aria-expanded', String(!compact));
 
 window.dispatchEvent(new Event('resize'));
}
setRailCompact(false);
railToggle.onclick = () => setRailCompact(!taskRail.hidden);
const setReviewPage = setPage;
setPage = function(next) {
 setReviewPage(next);
 railToggle.hidden = next !== 'review';
 if (next !== 'review') $('fine').hidden = true;
};

// Resize the viewing area in the layout, keeping the existing video and deck mounted.
const playerView = $('viewers');
const heightGrip = document.createElement('button');
heightGrip.type = 'button';
heightGrip.className = 'player-height-grip';
heightGrip.setAttribute('aria-label', '调整视频高度。上下键调整，Home 恢复');
heightGrip.title = '上下拖动调整画面高度 · 双击恢复';
const transport = document.createElement('div');
transport.className = 'player-transport';
const deck = playerView.nextElementSibling;
playerView.after(transport);
const fineTools = $('fine');
transport.append(heightGrip, deck, fineTools);
// ================= v4.7.4 2026-11-22 =================
// 把「时间码 + 进度条 + 打点道」提到画面正下方，并吸在面板底边：画面拖高后
// 不用先滚到底也能定位。只吸这一组（约 47px），不像 4.7.2 之前整组控制台压住画面。
const seekBar = document.createElement('div');
seekBar.className = 'transport-seek';
const seekRow = document.createElement('div');
seekRow.className = 'transport-seek-row';
const laneRow = deck.querySelector('#lane');
const seekInput = $('seek');
const clockLabel = $('clock');
const soundMenu = deck.querySelector('.timehead .topmenu');
if (seekInput && clockLabel && laneRow) {
 if (laneRow) seekBar.append(laneRow);
 seekRow.append(clockLabel, seekInput);
 const playButton = $('play');
 if (playButton) seekRow.append(playButton);
 if (soundMenu) seekRow.append(soundMenu);
 seekBar.append(seekRow);
 playerView.after(seekBar);
 const timeHead = deck.querySelector('.timehead');
 if (timeHead && !timeHead.children.length) timeHead.remove();
}
$('fine-toggle').setAttribute('aria-controls', 'fine');
$('fine-toggle').setAttribute('aria-expanded', 'false');
$('fine-toggle').addEventListener('click', () => {
 $('fine-toggle').setAttribute('aria-expanded', String(!fineTools.hidden));
});
window.addEventListener('keydown', event => {
 if (event.key === 'Escape' && !fineTools.hidden) {
  fineTools.hidden = true;
  $('fine-toggle').setAttribute('aria-expanded', 'false');
  event.stopPropagation();
 }
}, true);
let heightDrag;
let playerHeight;
function applyPlayerHeight(value) {
 // The document column and reference shelf must not cap the desired video height.
 const max = Math.max(1600, innerHeight * 2);
 playerHeight = Math.round(Math.max(120, Math.min(value, max)));
 playerView.style.setProperty('--review-player-height', playerHeight + 'px');
 heightGrip.setAttribute('aria-description', '当前高度 ' + playerHeight + ' 像素');
}
function resetPlayerHeight() {
 playerHeight = undefined;
 playerView.style.removeProperty('--review-player-height');
 heightGrip.removeAttribute('aria-description');
}
heightGrip.onpointerdown = event => {
 if (event.button !== 0 || !event.isPrimary) return;
 event.preventDefault();
 heightGrip.focus({preventScroll:true});
 heightDrag = {id:event.pointerId, y:event.clientY, height:playerView.offsetHeight};
 try { heightGrip.setPointerCapture(event.pointerId); } catch (_) { /* window tracking remains active */ }
};
window.addEventListener('pointermove', event => {
 if (heightDrag?.id !== event.pointerId) return;
 if (!(event.buttons & 1)) { heightDrag = undefined; return; }
 applyPlayerHeight(heightDrag.height + event.clientY - heightDrag.y);
}, true);
for (const type of ['pointerup', 'pointercancel']) {
 window.addEventListener(type,event => {
  if (heightDrag?.id === event.pointerId) heightDrag = undefined;
 },true);
}
window.addEventListener('blur', () => { heightDrag = undefined; });
heightGrip.ondblclick = resetPlayerHeight;
heightGrip.onkeydown = event => {
 if (!['ArrowDown','ArrowUp','Home'].includes(event.key)) return;
 event.preventDefault();
 event.stopPropagation();
 if (event.key === 'Home') resetPlayerHeight();
 else applyPlayerHeight(playerView.offsetHeight + (event.key === 'ArrowDown' ? 24 : -24));
};

const refClock=document.createElement('span');refClock.className='media-clock';$('reference-controls').append(refClock);
const syncRefBase=syncReference;syncReference=function(){syncRefBase();const v=$('reference-stage').querySelector('video,audio');refClock.textContent=v?(v.currentTime||0).toFixed(3)+' / '+(Number.isFinite(v.duration)?v.duration.toFixed(3):'—')+' 秒':'';};
// Keep image references on the same control-row baseline too.
const openReferenceBase=openAsset;openAsset=function(i){openReferenceBase(i);if(reference>=0){$('reference-controls').hidden=false;const a=task().assets[reference];const timed=a.role==='video'||a.role==='audio';$('ref-play').hidden=$('ref-seek').hidden=!timed;refClock.textContent=timed?'读取时长…':'图片';}};
/* v4.7.5: one magnify entry with a snapshot. Exiting restores layout,
   manuscript scroll, reference selection and playback position. */
let overlaySnapshot=null;
function toggleMediaOverlay(force){
 const on=typeof force==='boolean'?force:!document.body.classList.contains('media-overlay');
 if(on&&!overlaySnapshot){
  const doc=$('review-doc');
  overlaySnapshot={scroll:doc?doc.scrollTop:0,reference:reference,
                   at:target()?.currentTime||0,seek:$('seek').value,fineHidden:$('fine').hidden};
  target()?.pause();
 }
 document.body.classList.toggle('media-overlay',on);
 document.body.classList.remove('expanded-media');
 $('expand').textContent=on?'关闭放大':'放大画面';
 if(!on&&overlaySnapshot){
  const state=overlaySnapshot;overlaySnapshot=null;
  requestAnimationFrame(()=>{
   const doc=$('review-doc');if(doc)doc.scrollTop=state.scroll;
   if(state.reference>=0&&reference!==state.reference)openAsset(state.reference);
   const v=target();if(v&&Number.isFinite(v.duration))v.currentTime=state.at;
   $('seek').value=state.seek;syncPlayer();
  });
 }
}
$('expand').onclick=()=>toggleMediaOverlay();
window.addEventListener('keydown',event=>{
 if(event.key==='Escape'&&document.body.classList.contains('media-overlay')){
  event.preventDefault();event.stopPropagation();toggleMediaOverlay(false);
 }
},true);
// Short loop for checking action/sound order. Stop returns to the saved position.
const loopTools=document.createElement('div');loopTools.className='loop-tools';loopTools.innerHTML='<span>局部复播</span><input aria-label="循环起点" type="number" min="0" step="0.001" value="0"><span>至</span><input aria-label="循环终点" type="number" min="0" step="0.001" value="1"><button>循环播放</button>';$('fine').append(loopTools);
const [loopStart,loopEnd]=loopTools.querySelectorAll('input'),loopButton=loopTools.querySelector('button');let loop=null;
function stopLoop(restore=true){const v=target();if(loop&&v){v.pause();if(restore)v.currentTime=loop.returnAt;}loop=null;loopButton.textContent='循环播放';}
loopButton.onclick=async()=>{const v=target();if(loop){stopLoop();return;}const start=Number(loopStart.value),end=Number(loopEnd.value);if(!v||!Number.isFinite(v.duration)||start<0||end<=start||end>v.duration)return note('请填写视频范围内的有效区间');loop={start,end,returnAt:v.currentTime,media:v};v.currentTime=start;try{await v.play();loopButton.textContent='停止并返回';}catch(e){stopLoop(false);note('循环播放未启动');}};
$('target-stage').addEventListener('timeupdate',e=>{if(loop&&e.target===loop.media&&e.target.currentTime>=loop.end)e.target.currentTime=loop.start;},true);
const switchReviewTask=changeTask;changeTask=async function(id){stopLoop(false);await switchReviewTask(id);};
// Per-paragraph checking progress stays lightweight and outside copied text.
let checkProgress={};try{checkProgress=JSON.parse(localStorage.getItem('r2v-check-progress')||'{}');}catch(e){}
const renderParagraphs=renderDocs;
renderDocs=function(){renderParagraphs();if(editing)return;const id=current;for(const row of $('review-doc').querySelectorAll('.docline[data-time]')){if(row.querySelector('.check-state'))continue;const time=row.dataset.time,key=id+':'+time+':'+row.textContent;const button=document.createElement('button');button.className='check-state';const labels=['○ 待核','✓ 已核','! 返修'];button.textContent=labels[checkProgress[key]||0];button.onclick=()=>{checkProgress[key]=((checkProgress[key]||0)+1)%3;button.textContent=labels[checkProgress[key]];try{localStorage.setItem('r2v-check-progress',JSON.stringify(checkProgress));}catch(e){note('核对进度未保存');}};row.prepend(button);}};
// Marker hover reads a frame only after a short dwell, with one decoder at a time.
const markerPreview=document.createElement('div');markerPreview.className='marker-preview';markerPreview.hidden=true;document.body.append(markerPreview);let hoverTimer=null,hoverVideo=null,hoverGeneration=0;
function clearMarkerPreview(){clearTimeout(hoverTimer);hoverGeneration++;markerPreview.hidden=true;if(hoverVideo){hoverVideo.removeAttribute('src');hoverVideo.load();hoverVideo=null;}}
$('lane').addEventListener('pointerover',e=>{const pin=e.target.closest('.pin');if(!pin)return;clearMarkerPreview();const index=[...$('lane').children].indexOf(pin),mark=task().marks[index],a=task().assets.find(x=>x.role==='target');if(!mark||!a?.ready)return;const generation=hoverGeneration;hoverTimer=setTimeout(()=>{markerPreview.textContent=mark.at.toFixed(3)+' 秒 · '+(kindMeta[mark.kind]?.[0]||'标记')+' '+(mark.note||'');const box=pin.getBoundingClientRect();markerPreview.style.left=Math.max(8,Math.min(innerWidth-215,box.left))+'px';markerPreview.style.top=Math.max(8,box.top-155)+'px';markerPreview.hidden=false;const v=document.createElement('video');hoverVideo=v;v.muted=true;v.preload='auto';v.onloadedmetadata=()=>{if(generation===hoverGeneration)v.currentTime=Math.min(mark.at,Math.max(0,v.duration-.001));};v.onseeked=()=>{if(generation!==hoverGeneration)return;try{const c=document.createElement('canvas');c.width=280;c.height=160;c.getContext('2d').drawImage(v,0,0,c.width,c.height);const img=document.createElement('img');img.src=c.toDataURL();markerPreview.prepend(img);}catch(e){}v.removeAttribute('src');v.load();if(hoverVideo===v)hoverVideo=null;};v.src=a.url;},300);});
$('lane').addEventListener('pointerout',clearMarkerPreview);
$('lane').addEventListener('dblclick',e=>{const pin=e.target.closest('.pin');if(!pin)return;const mark=task().marks[[...$('lane').children].indexOf(pin)],v=target();if(mark&&v){loopStart.value=Math.max(0,mark.at-.6).toFixed(3);loopEnd.value=Math.min(v.duration,mark.at+.8).toFixed(3);note('复播区间已设定');}});
renderTasks();renderDocs();syncPlayer();
