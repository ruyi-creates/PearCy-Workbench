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
 while(Date.now()<deadline){const reply=await clientFetch(BASE+'result/'+ticket.id+'?wait=1',{},6000);if(!reply.ok)throw Error('客户端连接中断');const result=await reply.json();if(result.pending){await delay(40);continue}if(!result.ok)throw Error(result.message||'操作失败');return result;}
 throw Error('操作仍未返回，请检查客户端状态');
}
async function run(action,data={}){try{return await api(action,data)}catch(e){note(e.message);throw e}}
function mediaURL(a){return BASE+'file/'+a.fileId+'?v='+encodeURIComponent(a.version||'')}
function thumbURL(a){return BASE+'thumb/'+a.fileId+'?v='+encodeURIComponent(a.version||'')}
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
 const failed=(t.assets||[]).filter(a=>!a.ready&&(!a.skipped||a.auto_skipped)&&(a.error||['failed','missing'].includes(a.status_code)));
 if(!failed.length)return t.phase==='completed'?'全部素材已落盘且非空':'等待下载或下载中';
 return failed.map(a=>(a.label||a.role||'素材')+'：'+(a.error||a.status_code||'未知原因')).join('；');
}
/* 可导出的诊断摘要：动作链路（action）→ start 返回/异常（start_response）→
   worker 是否创建/存活/退出及错误，再逐素材给状态。不含粘贴正文与素材链接。 */
function downloadDiagnosticSummary(){
 const safeError = value => {
  if (!value) return '';
  const message=String(value);
  const code=message.match(/\b(?:401|403|404|408|429|500|502|503|504)\b/)?.[0];
  if (code) return 'HTTP '+code;
  if (/timeout|timed out|超时/i.test(message)) return 'timeout';
  if (/permission|denied|权限/i.test(message)) return 'permission';
  if (/network|connect|网络|连接/i.test(message)) return 'connection';
  return 'other';
 };
 const safeAction = action => action ? {action:action.action,ok:!!action.ok,error:safeError(action.message)} : null;
 const worker=snapshot.worker;
 const identity=document.documentElement.dataset;
 const video=target();
 const quality=video?.getVideoPlaybackQuality?.();
 const buffered=video?.buffered;
 return JSON.stringify({
  generated_at:new Date().toISOString(),
  version:identity.appVersion,
  platform:identity.platform,
  architecture:identity.architecture,
  download_state:snapshot.download_state||'',
  busy:!!snapshot.busy,parsing:!!snapshot.parsing,
  action:safeAction(snapshot.last_action||snapshot.start_response),
  start_response:safeAction(snapshot.start_response),
  worker:worker ? {...worker,last_error:safeError(worker.last_error)} : null,
  ui:{page,docMode,tasks:tasks.length,ingesting},
  playback:video ? {...playbackDiagnostics.get(video), width:video.videoWidth,height:video.videoHeight,
   error_code:video.error?.code ?? playbackDiagnostics.get(video)?.error_code,
   quality:$('target-quality')?.value,ready_state:video.readyState,
   dropped_frames:quality?.droppedVideoFrames,total_frames:quality?.totalVideoFrames,
   buffered_end:buffered?.length?buffered.end(buffered.length-1):null} : null,
  save_error:window.pearcySaveError || null,
  tasks:tasks.map(t=>({phase:t.phase,ready:t.ready,total:t.total,
   diagnosis:t.phase==='completed'?'全部素材已落盘':'参见逐素材状态',
   assets:(t.assets||[]).map(a=>({role:a.role,ready:a.ready,status_code:a.status_code||'',
    error:safeError(a.error),skipped:!!a.skipped}))})),
 },null,2);
}
function normalize(t){return {...t,name:t.sample,row:String(t.row??(t.display||t.sample||'未编号')),sourceRow:t.row,caption:t.existing_caption||'',at:t.view?.position||0,duration:t.duration??null,marks:(t.markers||[]).map(m=>({...m,at:m.time})),phase:downloadPhase(t,!!snapshot.busy),progress:t.total?Math.floor(100*t.ready/t.total):0,assets:t.assets.map(a=>({...a,role:a.role==='target_video'?'target':a.role==='reference_video'?'video':a.role==='reference_audio'?'audio':a.role==='reference_image'?'image':a.role,file:a.ready,url:a.ready?mediaURL(a):null,thumbUrl:a.ready&&a.role==='reference_image'?thumbURL(a):null}))};}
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
function renderTasks(){ $('task-count').textContent=tasks.length+' 题';$('tasks').replaceChildren();for(const t of tasks){const n=document.createElement('div');n.className='task'+(t.id===current?' sel':'');n.tabIndex=0;n.setAttribute('role','button');n.setAttribute('aria-label','任务 '+t.row);const id=String(t.sample||t.name||'');const shortId=id.length>27?id.slice(0,15)+'…'+id.slice(-10):id;const ready=t.phase==='completed';const label=PHASE_LABEL[t.phase]||'等待下载';const status=ready?'✓ '+label:t.phase==='downloading'?label+' '+t.ready+'/'+t.total:label;const cls=ready?'ok':(['failed','partial_failed'].includes(t.phase)?'fail':'wait');n.innerHTML='<span class="tno '+(t.row.length>3?'long':'')+'">'+esc(t.row===id?shortId:t.row)+'</span>'+categoryBadge(t)+'<div class="tmeta">'+(t.row===id?'':'<div class="tname" title="'+esc(id)+'">'+esc(shortId)+'</div>')+'<div class="tsub">'+t.ready+'/'+t.total+' 项素材 · '+esc(R2VClassification.classifyTask(t.duration,t.assets).label)+'</div></div><div class="inline-state"><span class="st '+cls+'" title="'+esc(downloadDiagnosis(t))+'">'+esc(status)+'</span></div>';
 if(!ready&&!snapshot.busy){const retry=document.createElement('button');retry.textContent='重试';retry.onclick=async e=>{e.stopPropagation();try{await run('retry_task',{task:t.id});await reload()}catch(e){}};n.querySelector('.inline-state').append(retry)}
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
  if(!window.pywebview?.api?.pick_directory)throw Error('目录选择服务不可用，请重新启动客户端');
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
  task().mark_c_sections,task().ai_draft,task().quality_document||null,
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
function mountMedia(host,a,isTarget=false){host.querySelectorAll('video,audio').forEach(v=>{v.pause();v.removeAttribute('src');v.load()});host.replaceChildren();if(!a?.ready){const empty=document.createElement('div');empty.className='placeholder';empty.textContent=a?'素材尚未下载':'选择任务后显示素材';host.append(empty);return}const owner=task(),key=assetKey(a),node=document.createElement(a.role==='image'?'img':a.role==='audio'?'audio':'video');if(a.url)node.src=a.url;if(a.role==='image'){node.alt=a.label;node.onclick=()=>{$('large-image').src=a.url;$('image-layer').hidden=false};}else{node.preload='metadata';node.playsInline=true;node.controls=false;node.draggable=false;node.addEventListener('error',()=>note('播放失败，可右键素材用系统打开'));if(isTarget){mediaKey=key;const frame=(now,meta)=>{const delta=meta.mediaTime-seenFrames.get(node);if(!node.paused&&!node.seeking&&delta>.005&&delta<.1)node.dataset.frameDuration=String(delta);seenFrames.set(node,meta.mediaTime);if(node.isConnected)node.requestVideoFrameCallback(frame)};if(node.requestVideoFrameCallback)node.requestVideoFrameCallback(frame);node.onloadedmetadata=()=>{if(node.dataset.swappingProxy==='1'||owner.id!==current||mediaKey!==key)return;if(owner.view?.mediaKey&&owner.view.mediaKey!==key)owner.at=0;node.currentTime=Math.min(owner.at||0,Math.max(0,node.duration-.001));owner.duration=node.duration;syncPlayer();renderMarks();};for(const k of ['loadeddata','durationchange','canplay','timeupdate','seeked','play','pause','ended'])node.addEventListener(k,()=>{if(node.dataset.swappingProxy==='1')return;syncPlayer();if(['pause','ended','seeked'].includes(k)&&!scrubbing())savePosition(task())});node.onclick=togglePlay;}else{refKey=key;for(const k of ['loadedmetadata','timeupdate','seeked','play','pause'])node.addEventListener(k,()=>{if(node.dataset.swappingProxy==='1')return;syncReference()});node.onclick=toggleRef;}}host.append(node);}
// A mounted video owns its playback choice. Opening another task mounts original quality.
// Each lane owns its sound settings. Keep the same media node when zooming.
const soundLanes = {};
let volumeWrites = Promise.resolve();
function soundLane(key, label, button, parent) {
 const box=document.createElement('span'), pop=document.createElement('span'), slider=document.createElement('input'), percent=document.createElement('output');
 box.className='pc-volume';
 pop.className='pc-volume-pop';
 slider.type='range';slider.min='0';slider.max='100';slider.step='1';slider.value='100';
 slider.id=key+'-volume';slider.setAttribute('aria-label',label+'音量');
 button.type='button';
 if (button.parentElement) button.before(box); else parent.append(box);
 pop.append(slider,percent);
 box.append(button,pop);
 let node=null, level=100, muted=false, changed=false;
 function draw(){
  slider.value=String(muted?0:level);
  button.textContent=muted?'🔇':level<50?'🔉':'🔊';
  button.title=label+(muted?'恢复声音':'静音');
  button.setAttribute('aria-label',button.title);
  button.setAttribute('aria-pressed',String(muted));
  percent.textContent=slider.value+'%';
  slider.title=label+'音量 '+percent.textContent+' · 上下键调节';
 }
 function apply(save){
  if(node){node.volume=level/100;node.muted=muted;}
  draw();
  if(!save)return;
  changed=true;
  const patch={[key+'Volume']:level,[key+'Muted']:muted};
  volumeWrites=volumeWrites.then(()=>clientFetch(BASE+'prefs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(patch),keepalive:true}))
   .then(r=>{if(!r.ok)throw Error();}).catch(()=>note('音量偏好未保存'));
 }
 function set(value){
  const next=Math.max(0,Math.min(100,Math.round(value)));
  muted=next===0;
  if(next)level=next;
  apply(true);
 }
 const step=delta=>set((muted?0:level)+delta);
 button.onclick=()=>{muted=!muted;apply(true);};
 slider.oninput=()=>set(Number(slider.value));
 slider.onkeydown=e=>{
  if(!['ArrowUp','ArrowDown'].includes(e.key))return;
  e.preventDefault();e.stopPropagation();step(e.key==='ArrowUp'?5:-5);
 };
 draw();
 return {
  step,button,
  load(prefs){
   if(changed)return;
   level=prefs[key+'Volume']||100;muted=!!prefs[key+'Muted'];apply(false);
  },
  attach(media){
   node=media;
   if(media)media.addEventListener('volumechange',()=>{
    if(media!==node||media.dataset.swappingProxy)return;
    if(media.volume>0)level=Math.round(media.volume*100);
    muted=media.muted||media.volume===0;draw();
   });
   apply(false);
  }
 };
}
function activeSound(){
 const preview=document.querySelector('#r2v-media-viewer:not([hidden]) video');
 return preview?.dataset.r2vImmersiveRole==='reference'||(!preview&&document.activeElement?.closest('#reference-controls'))?soundLanes.reference:soundLanes.target;
}
document.addEventListener('keydown',e=>{
 if(page!=='review'||e.defaultPrevented||e.isComposing||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey||
    !$('dialog-layer').hidden||e.target.closest('input,textarea,select,dialog,[contenteditable],.review-doc,.player-height-grip,[role=separator],.task,.menulist'))return;
 if(e.key==='ArrowUp'||e.key==='ArrowDown'){
  e.preventDefault();activeSound().step(e.key==='ArrowUp'?5:-5);
 }
});

const mountOriginalMedia = mountMedia;
const playbackDiagnostics = new WeakMap();
let syncCompareEnabled = false;
let syncOffsetSec = 0;
let lastSyncSeekTs = -Infinity;
let syncSeekTimer = 0;

function isSyncCompareActive() {
 return Boolean(syncCompareEnabled && page === 'review' && reference >= 0 &&
  !$('reference-viewer')?.hidden && referencePlayer());
}

function syncRefToTarget(targetTime, immediate = false) {
 const ref = referencePlayer();
 if (!ref || !Number.isFinite(ref.duration) || ref.duration <= 0) return;
 const desired = Math.max(0, Math.min(ref.duration, (Number(targetTime) || 0) + syncOffsetSec));
 const applyNow = () => {
  clearTimeout(syncSeekTimer);
  syncSeekTimer = 0;
  lastSyncSeekTs = performance.now();
  if (Math.abs((ref.currentTime || 0) - desired) > 0.008) {
   try { ref.currentTime = desired; } catch (_) {}
  }
  syncReference();
 };
 if (immediate) {
  applyNow();
  return;
 }
 const elapsed = performance.now() - lastSyncSeekTs;
 if (!ref.seeking && elapsed >= 40) {
  applyNow();
 } else if (!syncSeekTimer) {
  syncSeekTimer = setTimeout(() => {
   syncSeekTimer = 0;
   if (isSyncCompareActive() && !ref.seeking) applyNow();
  }, Math.max(16, 40 - elapsed));
 }
}

function attachPlaybackQuality(video, asset, isTarget) {
 const control = $(isTarget ? 'target-quality' : 'reference-quality');
 let request = 0;
 let sourceMode = 'original';
 let choice = 'original';
 let userForcedChoice = false;
 let autoUpgraded = false;
 let triedCompatibility = false;
 const connected = () => video.isConnected;
 const status = text => {
  if (!connected()) return;
  control.title = text;
  control.setAttribute('aria-description', text);
  control.options[0].textContent = choice === 'original' ? text : '原画';
  control.options[1].textContent = choice === '720' ? text : '720P 流畅';
 };
 const select = mode => { choice = mode; control.value = mode; };
 const shouldAutoUse720Proxy = mediaInfo => {
  if (userForcedChoice || autoUpgraded || !mediaInfo) return false;
  const w = Number(mediaInfo.width || 0), h = Number(mediaInfo.height || 0);
  if (!w || !h) return false;
  const hi = Math.max(w, h), lo = Math.min(w, h);
  if (hi > 1920 || lo > 1088) return true;
  if (isSyncCompareActive() && (hi > 1280 || lo > 720)) return true;
  return false;
 };
 video._requestAutoProxy = () => {
  const mediaInfo = playbackDiagnostics.get(video)?.media;
  if (!userForcedChoice && choice === 'original' && sourceMode === 'original' && shouldAutoUse720Proxy(mediaInfo)) {
   autoUpgraded = true;
   select('720');
   prepare('720');
  }
 };

 function changeSource(url, mode, label, token) {
  if (!connected() || token !== request) return;
  if (sourceMode === mode) { status(label); return; }
  if (isTarget ? $('seek').dataset.scrubbing || $('fine-seek').dataset.scrubbing
               : $('ref-seek').dataset.scrubbing) {
   setTimeout(() => changeSource(url, mode, label, token), 150);
   return;
  }
  const previous = {url:video.src, mode:sourceMode};
  const at = Number.isFinite(video.currentTime) && video.readyState
   ? video.currentTime : (isTarget ? task().at || 0 : 0);
  const playing = !video.paused && !video.ended;
  const {playbackRate, muted, volume} = video;
  control.disabled = true;
  video.dataset.swappingProxy = '1';
  function settle(ok) {
   video.removeEventListener('loadedmetadata', onLoad);
   video.removeEventListener('error', onError);
   if (!connected()) return;
   if (!ok && video.src !== previous.url) {
    status('切换失败，恢复中');
    listen(previous.url);
    return;
   }
   sourceMode = ok && video.src !== previous.url ? mode : previous.mode;
   delete video.dataset.swappingProxy;
   control.disabled = false;
   if (sourceMode !== mode) select(sourceMode === '720' ? '720' : 'original');
   status(sourceMode === mode && ok ? label : '画质切换失败');
   if (!ok) return;
   video.currentTime = Math.min(at, Math.max(0, video.duration - .001));
   Object.assign(video, {playbackRate, muted, volume});
   seenFrames.delete(video);
   if (isTarget) {
    task().duration = video.duration;
    syncPlayer();
    renderMarks();
   } else {
    syncReference();
   }
   if (playing) video.play().catch(() => {});
  }
  const onLoad = () => settle(true);
  const onError = () => settle(false);
  function listen(nextUrl) {
   video.addEventListener('loadedmetadata', onLoad);
   video.addEventListener('error', onError);
   video.src = nextUrl;
  }
  listen(url);
 }

 async function prepare(mode) {
  const token = ++request;
  if (mode === 'compat') triedCompatibility = true;
  const query = new URLSearchParams({v:asset.version || '', q:mode});
  const deadline = Date.now() + 13 * 60 * 1000;
  while (connected() && token === request) {
   let state;
   try {
    const response = await fetch(BASE + 'prepare-playback/' + asset.fileId + '?' + query);
    if (response.ok) {
     const result=await response.json();
     state=result.state;
     if (token===request) playbackDiagnostics.set(video,{
      ...playbackDiagnostics.get(video),media:result.media,proxy:result.proxy,state,
     });
    }
   } catch (_) {}
   if (!connected() || token !== request) return;
   if (state === 'ready') {
    const compat = mode !== '720';
    changeSource(BASE + 'playback/' + asset.fileId + '?' + query,
                 compat ? 'compat' : '720', compat ? '兼容播放' : '720P 流畅', token);
    return;
   }
   if (state === 'original') {
    const mediaInfo = playbackDiagnostics.get(video)?.media;
    changeSource(asset.url, 'original', mode === '720' ? '720P · 播放原片' : '原画', token);
    if (mode === 'original' && shouldAutoUse720Proxy(mediaInfo)) {
     autoUpgraded = true;
     select('720');
     prepare('720');
    }
    return;
   }
   if (state !== 'pending' || Date.now() > deadline) {
    select(sourceMode === '720' ? '720' : 'original');
    status(state === 'unavailable' ? '缺少转码工具' : '画质准备失败');
    return;
   }
   status(mode === '720' ? '准备 720P…' : '准备兼容播放…');
   await new Promise(resolve => setTimeout(resolve, 800));
  }
 }

 control.hidden = false;
 control.disabled = !asset.fileId;
 select('original');
 status('原画');
 control.onchange = () => { userForcedChoice = true; select(control.value); prepare(choice); };
 if (!asset.fileId) return;
 video.addEventListener('error', () => {
  playbackDiagnostics.set(video,{...playbackDiagnostics.get(video),error_code:video.error?.code});
  if (connected() && !triedCompatibility && !video.dataset.swappingProxy && choice === 'original') prepare('compat');
 });
 prepare('original');
}

mountMedia = function(host, asset, isTarget = false) {
 const control = $(isTarget ? 'target-quality' : 'reference-quality');
 control.hidden = true;
 mountOriginalMedia(host, asset, isTarget);
 const player = host.querySelector('video,audio');
 soundLanes[isTarget?'target':'reference']?.attach(player);
 if (player) {
  const rate = Number($('speed')?.value || 1);
  if (Number.isFinite(rate) && rate > 0) player.playbackRate = rate;
  player.addEventListener('loadedmetadata', () => {
   const latestRate = Number($('speed')?.value || 1);
   if (Number.isFinite(latestRate) && latestRate > 0) player.playbackRate = latestRate;
   if (!isTarget && isSyncCompareActive()) {
    const tgt = target();
    syncRefToTarget(tgt?.currentTime || 0, true);
    if (tgt && !tgt.paused && !tgt.ended) {
     const expected = (tgt.currentTime || 0) + syncOffsetSec;
     if (expected >= -0.02 && expected < (player.duration || 0) - 0.03) player.play().catch(()=>{});
    }
   }
  });
  if (isTarget) {
   player.addEventListener('timeupdate', () => {
    if (!isSyncCompareActive()) return;
    if ($('seek')?.dataset.scrubbing || $('fine-seek')?.dataset.scrubbing || $('ref-seek')?.dataset.scrubbing) return;
    const ref = referencePlayer();
    if (!ref || !Number.isFinite(ref.duration) || ref.duration <= 0) return;
    const expected = (player.currentTime || 0) + syncOffsetSec;
    if (expected >= ref.duration - 0.02 || expected < -0.02) {
     if (!ref.paused) ref.pause();
     return;
    }
    if (!player.paused && !player.ended) {
     if (ref.paused && !ref.seeking) {
      try { ref.currentTime = Math.max(0, expected); } catch (_) {}
      ref.play().catch(()=>{});
     } else if (!ref.seeking && Math.abs((ref.currentTime || 0) - expected) > 0.2) {
      try { ref.currentTime = Math.max(0, expected); } catch (_) {}
     }
    }
   });
  }
 }
 player?.addEventListener('play', () => {
  if (isSyncCompareActive()) return;
  const peer = isTarget ? referencePlayer() : target();
  if (peer && peer !== player && !peer.paused && !peer.muted && !player.muted) peer.pause();
 });
 const video = host.querySelector('video');
 if (!video) return;

 attachPlaybackQuality(video, asset, isTarget);
};
const storageButton=document.createElement('button');
storageButton.type='button';
storageButton.textContent='缓存管理';
document.querySelector('#more .menulist').append(storageButton);
storageButton.onclick=()=>{
 $('more').open=false;
 showDialog('<h2>缓存管理</h2><p id="playback-storage-size" role="status">统计中…</p>'+
  '<div class="buttons"><button id="playback-storage-clean">清理可释放缓存</button>'+
  '<button id="playback-storage-close">关闭</button></div>',()=>{
  const description=$('playback-storage-size');
  const clean=$('playback-storage-clean');
  async function update(remove){
   clean.disabled=true;
   try{
    const result=await clientFetch(BASE+'playback-storage',remove?{method:'POST'}:{});
    if(!result.ok)throw Error('读取失败');
    const bytes=await result.json();
    const format=value=>(value/1024**2).toFixed(1)+' MB';
    description.textContent='播放 '+format(bytes.playback)+' · 缩略图 '+format(bytes.thumbnail)+
     ' · 临时 '+format(bytes.temporary);
   }catch(error){description.textContent='缓存操作失败：'+error.message;}
   finally{clean.disabled=false;}
  }
  $('playback-storage-close').onclick=hideDialog;
  clean.onclick=()=>update(true);
  update(false);
 });
};
// Use explicit pointer tracking with seeking-gated audible scrubbing and clean AVPlayer handoff on release.
function bindScrubber(rail, getMedia) {
 let drag = null;
 let frame = 0;
 let generation = 0;
 // Coalesce pointer input and keep at most one decoder request in flight.
 const SCRUB_INTERVAL_MS = 33;
 function seekTo(media, at) {
  if (!media || media !== getMedia() || !Number.isFinite(media.duration)) return;
  const clamped = Math.max(0, Math.min(at, media.duration));
  media.currentTime = clamped;
  if (isSyncCompareActive() && (rail.id === 'seek' || rail.id === 'fine-seek')) {
   syncRefToTarget(clamped, false);
  }
 }
 function sample(event) {
  const rect = rail.getBoundingClientRect();
  const min = Number(rail.min), max = Number(rail.max);
  const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left - 7) / Math.max(1, rect.width - 14)));
  rail.value = min + fraction * (max - min);
  const next = Number(rail.value);
  // During a continuous reverse sweep, forward decoding competes with each seek.
  if (next < drag.at && !drag.reversing) {
   drag.reversing = true;
   drag.media.pause();
  }
  if (drag.reversing && next !== drag.at && rail.id !== 'fine-seek') {
   clearTimeout(drag.listen);
   const owner = drag;
   drag.listen = setTimeout(() => {
    if (drag !== owner || owner.media !== getMedia()) return;
    owner.reversing = false;
    owner.media.play().catch(()=>{});
   }, 160);
  }
  drag.at = next;
 }
 function scheduleAudibleSeek() {
  const pending = drag;
  if (!pending || pending.timer || pending.waiting) return;
  const {media} = pending;
  if (media !== getMedia() || !Number.isFinite(media.duration)) return;
  const delay = SCRUB_INTERVAL_MS - (performance.now() - pending.lastSeekTs);
  const retry = () => {
   clearTimeout(pending.timer);
   pending.timer = 0;
   media.removeEventListener('seeked', retry);
   pending.waiting = null;
   if (pending === drag) scheduleAudibleSeek();
  };
  if (media.seeking) {
   pending.waiting = retry;
   media.addEventListener('seeked', retry, {once:true});
   pending.timer = setTimeout(retry, 100);
  } else if (delay > 0) {
   pending.timer = setTimeout(retry, delay);
  } else {
   pending.lastSeekTs = performance.now();
   seekTo(media, pending.at);
  }
 }
 function finish(event, finalPosition = false) {
  if (!drag || (event?.pointerId != null && event.pointerId !== drag.id)) return;
  if (finalPosition) sample(event);
  const {media, at, id, wasPlaying, timer, waiting} = drag;
  clearTimeout(drag.listen);
  const completed = generation;
  if (waiting) media.removeEventListener('seeked', waiting);
  drag = null;
  clearTimeout(timer);
  cancelAnimationFrame(frame);
  frame = 0;
  // Clean pause -> final seek -> seeked -> play handoff resets WKWebView AVPlayer audio/video pipelines cleanly.
  if (media && media === getMedia() && Number.isFinite(media.duration)) {
   media.pause?.();
   const targetAt = Math.max(0, Math.min(at, media.duration));
   if (isSyncCompareActive()) {
    if (rail.id === 'seek' || rail.id === 'fine-seek') {
     const ref = referencePlayer();
     ref?.pause?.();
     syncRefToTarget(targetAt, true);
    } else if (rail.id === 'ref-seek') {
     const tgt = target();
     if (tgt) {
      syncOffsetSec = targetAt - (tgt.currentTime || 0);
      window.R2VSyncCompare?.refreshUi?.();
     }
    }
   }
   const resumeIfNeeded = () => {
    if (completed !== generation || !wasPlaying || media !== getMedia() || !media.isConnected) return;
    media.play?.().catch?.(() => {});
    if (isSyncCompareActive() && (rail.id === 'seek' || rail.id === 'fine-seek')) {
     const ref = referencePlayer();
     const expected = targetAt + syncOffsetSec;
     if (ref && Number.isFinite(ref.duration) && expected >= -0.02 && expected < ref.duration - 0.03) {
      ref.play?.().catch?.(() => {});
     }
    }
   };
   if (wasPlaying) {
    let resumed = false;
    const onSettled = () => { if (resumed) return; resumed = true; clearTimeout(fallback); resumeIfNeeded(); };
    const fallback = setTimeout(onSettled, 120);
    media.addEventListener?.('seeked', onSettled, {once: true});
   }
   media.currentTime = targetAt;
  }
  // v4.7.5: remember the exact final scrub position so a digit key pressed
  // immediately after release marks the settled frame, not an in-flight seek.
  window.__lastScrub = rail.id === 'ref-seek' ? null : {rail:rail.id, at, ts:performance.now()};
  delete rail.dataset.scrubbing;
  if (rail.hasPointerCapture(id)) rail.releasePointerCapture(id);
 }
 rail.onpointerdown = event => {
  if (drag || event.button !== 0 || !event.isPrimary || rail.disabled) return;
  const media = getMedia();
  if (!media || !Number.isFinite(media.duration)) return;
  event.preventDefault();
  rail.focus({preventScroll:true});
  const wasPlaying = rail.id !== 'fine-seek' && !media.paused && !media.ended;
  generation++;
  drag = {media, id:event.pointerId, at:media.currentTime, wasPlaying, lastSeekTs:-Infinity, timer:0};
  rail.dataset.scrubbing = 'true';
  if (media === target()) stopLoop(false);
  if (rail.id === 'fine-seek') media.pause();
  else if (media.paused) media.play().catch(()=>{});
  try { rail.setPointerCapture(event.pointerId); } catch (_) { /* continue through window listeners */ }
  sample(event);
  scheduleAudibleSeek();
 };
 function moveScrubber(event) {
  if (drag?.id !== event.pointerId) return;
  if (!(event.buttons & 1)) { finish(event); return; }
  sample(event);
  if (!frame) frame = requestAnimationFrame(() => {
   frame = 0;
   scheduleAudibleSeek();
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
 rail.oninput = () => { if (!drag) seekTo(getMedia(), Number(rail.value)); };
 rail.onchange = null;
 rail.addEventListener('keydown', event => { if (event.key.startsWith('Arrow')) event.stopPropagation(); });
}
for (const [id, getMedia] of [['seek',target],['fine-seek',target],
 ['ref-seek',()=>$('reference-stage').querySelector('video,audio')]]) bindScrubber($(id),getMedia);
$('undo-mark').onclick=()=>{const before=structuredClone(task().marks);task().marks=undo;undo=before;renderMarks();persistMarks()};
window.addEventListener('keydown',e=>{if(page==='review'&&!textEditing(e.target)&&!e.isComposing&&!e.defaultPrevented&&!scrubbing()&&(e.ctrlKey||e.metaKey)&&!e.shiftKey&&e.key==='z'){e.preventDefault();$('undo-mark').click()}});
// Existing dialog edits and marker drags share the timeline's single-step undo.
const editMarkerDialog = editMark;
editMark = function(mark) {
 const owner = current;
 const before = structuredClone(task().marks);
 editMarkerDialog(mark);
 for (const id of ['save-mark', 'delete-mark']) {
  const button = $(id);
  const commit = button.onclick;
  button.onclick = event => {
   if (current !== owner) { hideDialog(); return; }
   commit(event);
   if ($('dialog-layer').hidden) undo = before;
  };
 }
};
const baseRenderMarks = renderMarks;
renderMarks = function() {
 baseRenderMarks();
 const lane = $('lane');
 const duration = target()?.duration;
 if (!Number.isFinite(duration) || duration <= 0) return;
 const marks = [...task().marks];
 const owner = current;
 for (const [index, pin] of [...lane.querySelectorAll('.pin')].entries()) {
  const mark = marks[index];
  const meta = kindMeta[mark.kind] || ['标记', '#e34020', '◆'];
  pin.style.setProperty('--pin-color', meta[1]);
  pin.title = mark.at.toFixed(3) + ' 秒 · ' + meta[0] + (mark.note ? '：' + mark.note : '');
  const openGroup = event => {
   const group = marks.filter(item=>Math.abs(item.at-mark.at) / duration * lane.clientWidth < 13);
   if (group.length === 1) {seek(mark.at);return;}
   const box=pin.getBoundingClientRect();
   context({clientX:event.clientX || box.left,clientY:event.clientY || box.bottom},
    group.map(item=>[item.at.toFixed(3)+' 秒 · '+(kindMeta[item.kind]?.[0] || '时间点'),()=>editMark(item)]));
  };
  pin.onclick = openGroup;
  pin.onpointerdown = event => {
   if (event.button !== 0) return;
   const rect = lane.getBoundingClientRect();
   if (!rect.width) return;
   const origin = event.clientX;
   let moved = false;
   let at = mark.at;
   pin.setPointerCapture(event.pointerId);
   pin.onpointermove = move => {
    if (move.pointerId !== event.pointerId || (!moved && Math.abs(move.clientX-origin) < 4)) return;
    moved = true;
    const limit = mark.end ?? duration;
    at = Math.round(Math.max(0, Math.min(limit, (move.clientX-rect.left)/rect.width*duration))*1000)/1000;
    pin.style.left = at / duration * 100 + '%';
    pin.title = at.toFixed(3) + ' 秒';
   };
   const finish = end => {
    if (end.pointerId !== event.pointerId) return;
    pin.onpointermove = pin.onpointerup = pin.onpointercancel = pin.onlostpointercapture = null;
    if (!moved || owner !== current) return;
    pin.onclick = null;
    const live = task().marks.find(item=>item.id === mark.id);
    if (end.type === 'pointerup' && live) {
     undo = structuredClone(task().marks);
     live.at = at;
     task().marks.sort((left,right)=>left.at-right.at);
     persistMarks();
    }
    renderMarks();
   };
   pin.onpointerup = pin.onpointercancel = pin.onlostpointercapture = finish;
  };
 }
};
window.addEventListener('beforeunload',e=>{savePosition();if(dirtyDrafts.size||dirtyMarks.size||dirtySections.size||editing){e.preventDefault();e.returnValue=''}});
// Ready target files are measured with bounded concurrency (up to 3) so one slow header never stalls the batch.
let probing=false;const probed=new Set();async function probeDurations(){if(probing)return;probing=true;try{const queue=[];for(const t of tasks){const a=t.assets.find(x=>x.role==='target'&&x.ready);if(!a)continue;const key=t.id+':'+assetKey(a);if(t.duration!=null||probed.has(key))continue;probed.add(key);queue.push({t,a,key});}const probeOne=({t,a,key})=>new Promise(resolve=>{const v=document.createElement('video');let timer;const done=()=>{clearTimeout(timer);v.removeAttribute('src');v.load();resolve()};v.preload='metadata';v.onloadedmetadata=async()=>{const d=v.duration;if(Number.isFinite(d)&&d>0){try{await api('save_duration',{task:t.id,asset:a.id,fileId:a.fileId,version:a.version,size:a.size,duration:d});const currentTask=tasks.find(x=>x.id===t.id);if(currentTask&&assetKey(currentTask.assets.find(x=>x.role==='target'))===assetKey(a)){currentTask.duration=d;renderTasks()}}catch(e){probed.delete(key);note('时长未保存：'+e.message)}}done()};v.onerror=done;timer=setTimeout(done,15000);v.src=a.url;});const workers=Array.from({length:Math.min(3,queue.length)},async()=>{while(queue.length){await probeOne(queue.shift());}});await Promise.all(workers);}finally{probing=false}}
renderTasks();renderHome();renderReview(false);reload();
(function scheduleStatePoll(){
 const v=target();
 const playing=!!(v&&!v.paused&&!v.ended);
 const interval=(snapshot.busy||snapshot.parsing||queueRequested)?850:playing?2400:1200;
 setTimeout(()=>{reload().finally(scheduleStatePoll);},interval);
})();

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
 reviewTaskSelect.hidden = !compact;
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

// Focus review changes the existing layout without remounting either editor or player.
const focusReviewButton = document.createElement('button');
focusReviewButton.type = 'button';
focusReviewButton.textContent = '专注审核';
focusReviewButton.hidden = page !== 'review';
$('expand').before(focusReviewButton);
let railWasCompact = false;
function focusReview(on) {
 const active = document.body.classList.contains('focused-review');
 if (on === active) return;
 if (on) railWasCompact = taskRail.hidden;
 document.body.classList.toggle('focused-review', on);
 setRailCompact(on || railWasCompact);
 focusReviewButton.textContent = on ? '退出专注' : '专注审核';
 focusReviewButton.setAttribute('aria-pressed', String(on));
}
focusReviewButton.onmousedown = event => event.preventDefault();
focusReviewButton.onclick = () => focusReview(!document.body.classList.contains('focused-review'));
document.addEventListener('pearcy-page-change',()=>focusReview(false));
document.addEventListener('keydown',event=>{
 if(event.key==='Escape' && !event.defaultPrevented && !window.R2VImmersivePreview?.isOn()
    && $('dialog-layer').hidden && $('context').hidden && document.body.classList.contains('focused-review')){
  event.preventDefault();focusReview(false);
 }
});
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
const seekTrackRow = document.createElement('div');
seekTrackRow.className = 'transport-seek-track';
const seekRow = document.createElement('div');
seekRow.className = 'transport-seek-row';
const laneRow = deck.querySelector('#lane');
const seekInput = $('seek');
const clockLabel = $('clock');
const playbackFields = $('playback-fields');
if (seekInput && clockLabel && laneRow) {
 seekTrackRow.append(seekInput);
 if (laneRow) seekTrackRow.append(laneRow);
 seekBar.append(seekTrackRow);
 const playButton = $('play');
 if (playButton) seekRow.append(playButton);
 seekRow.append(clockLabel);
 const SPEED_PRESETS = [0.5, 1, 1.5, 2];
 const speedBtn = document.createElement('button');
 speedBtn.type = 'button';
 speedBtn.id = 'speed-cycle-btn';
 speedBtn.className = 'speed-cycle-btn';
 speedBtn.textContent = '1× ▾';
 speedBtn.title = '点击循环切换倍速（1× → 1.5× → 2× → 0.5×）';
 speedBtn.setAttribute('aria-label', '视频倍速');
 function applyPlaybackRate(rate) {
  const next = Number(rate);
  if (!Number.isFinite(next) || next <= 0) return;
  const sel = $('speed');
  if (sel) sel.value = String(next);
  const v = target();
  if (v) v.playbackRate = next;
  const refV = referencePlayer();
  if (refV) refV.playbackRate = next;
  speedBtn.textContent = next + '× ▾';
  speedBtn.dataset.rate = String(next);
  speedBtn.classList.toggle('active', Math.abs(next - 1) > 0.001);
  try { localStorage.setItem('pearcy.playbackRate', String(next)); } catch (_) {}
  document.dispatchEvent(new CustomEvent('pearcy-speed-change', {detail: {rate: next}}));
 }
 try {
  const savedRate = Number(localStorage.getItem('pearcy.playbackRate') || '');
  if (SPEED_PRESETS.some(r => Math.abs(r - savedRate) < 0.001)) applyPlaybackRate(savedRate);
 } catch (_) {}
 speedBtn.onclick = () => {
  const cur = Number($('speed')?.value || speedBtn.dataset.rate || 1);
  const order = [1, 1.5, 2, 0.5];
  const idx = order.findIndex(r => Math.abs(r - cur) < 0.001);
  applyPlaybackRate(order[(idx + 1) % order.length]);
 };
 window.r2vSetPlaybackRate = applyPlaybackRate;
 if ($('speed')) {
  $('speed').addEventListener('change', e => applyPlaybackRate(e.target.value));
 }
 seekRow.append(speedBtn, $('target-quality'));
 if (playbackFields) {
  seekRow.append($('mute'),playbackFields);
  clockLabel.title='双击输入秒数，回车定位并暂停';
  clockLabel.ondblclick=()=>{
   const field=$('seek-time');
   field.value=target()?.currentTime.toFixed(3)||0;
   clockLabel.after(field);clockLabel.hidden=true;
   field.onblur=()=>{clockLabel.hidden=false;playbackFields.append(field);};
   field.onkeydown=e=>{
    if(e.key==='Enter'&&field.value&&field.checkValidity()){seek(+field.value);field.blur();}
    if(e.key==='Escape')field.blur();
   };
   field.focus();field.select();
  };
 }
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
const savedHeight=Number(localStorage.getItem('pearcy.playerHeight'));
if(savedHeight>0)applyPlayerHeight(Math.min(innerHeight*.7,savedHeight));
function applyPlayerHeight(value) {
 // The document column and reference shelf must not cap the desired video height.
 const max = Math.max(1600, innerHeight * 2);
 playerHeight = Math.round(Math.max(120, Math.min(value, max)));
 localStorage.setItem('pearcy.playerHeight',String(playerHeight));
 playerView.style.setProperty('--review-player-height', playerHeight + 'px');
 heightGrip.setAttribute('aria-description', '当前高度 ' + playerHeight + ' 像素');
}
function resetPlayerHeight() {
 playerHeight = undefined;
 localStorage.removeItem('pearcy.playerHeight');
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

soundLanes.target=soundLane('target','目标视频',$('mute'),seekRow);
soundLanes.reference=soundLane('reference','参考素材',document.createElement('button'),$('reference-controls'));
soundLanes.target.attach(target());soundLanes.reference.attach(referencePlayer());
clientFetch(BASE+'prefs').then(r=>r.json()).then(p=>Object.values(soundLanes).forEach(lane=>lane.load(p))).catch(()=>{});
const refClock=document.createElement('span');refClock.className='media-clock';$('reference-controls').append(refClock);
const refSyncBtn=document.createElement('button');
refSyncBtn.type='button';
refSyncBtn.id='ref-sync-toggle';
refSyncBtn.className='ref-sync-btn';
refSyncBtn.textContent='同步';
refSyncBtn.setAttribute('aria-pressed','false');
refSyncBtn.title='开启后，参考视频/音频与目标视频同播同停、进度与倍速联动';
const refAlignBtn=document.createElement('button');
refAlignBtn.type='button';
refAlignBtn.id='ref-sync-align';
refAlignBtn.className='ref-sync-align-btn';
refAlignBtn.hidden=true;
refAlignBtn.textContent='0s 对齐';
refAlignBtn.title='点击锁定当前两画面时间差（适合延长/局部参考）；双击恢复从 0 秒对齐';
$('ref-play').after(refSyncBtn, refAlignBtn);

function formatSyncOffset(sec) {
 if (!Number.isFinite(sec) || Math.abs(sec) < 0.015) return '0s 对齐';
 return (sec > 0 ? '+' : '') + sec.toFixed(1) + 's';
}
function refreshSyncCompareUi() {
 refSyncBtn.setAttribute('aria-pressed', String(syncCompareEnabled));
 refSyncBtn.classList.toggle('on', syncCompareEnabled);
 refSyncBtn.textContent = syncCompareEnabled ? '同步中' : '同步';
 const timed = reference >= 0 && ['video', 'audio'].includes(task().assets[reference]?.role);
 refSyncBtn.hidden = !timed;
 refAlignBtn.hidden = !(timed && syncCompareEnabled);
 refAlignBtn.textContent = formatSyncOffset(syncOffsetSec);
}
function setSyncOffset(offsetSec, snapNow = false) {
 syncOffsetSec = Number.isFinite(offsetSec) ? Math.round(offsetSec * 1000) / 1000 : 0;
 refreshSyncCompareUi();
 if (snapNow && isSyncCompareActive()) {
  syncRefToTarget(target()?.currentTime || 0, true);
 }
}
function alignSyncOffset() {
 const tgt = target(), ref = referencePlayer();
 if (!tgt || !ref) return;
 if (Math.abs(syncOffsetSec) >= 0.02) {
  setSyncOffset(0, true);
  note('已恢复从 0 秒起点同步对齐');
 } else {
  const diff = (ref.currentTime || 0) - (tgt.currentTime || 0);
  setSyncOffset(diff, false);
  note(Math.abs(diff) < 0.02 ? '当前两画面已在同一秒位对齐' : '已锁定两画面时间差 ' + formatSyncOffset(diff));
 }
}
function setSyncCompare(enabled, quiet = false) {
 syncCompareEnabled = Boolean(enabled);
 refreshSyncCompareUi();
 if (syncCompareEnabled) {
  const tgt = target(), ref = referencePlayer();
  if (tgt && ref && !tgt.muted && !ref.muted && tgt.volume > 0 && ref.volume > 0) {
   ref.muted = true;
   if (!quiet) note('已开启双屏同步播放（参考轨默认静音防串音，点参考音量可双轨同听）');
  } else if (!quiet) {
   note('已开启双屏同步播放');
  }
  const rate = Number($('speed')?.value || 1);
  if (ref && Number.isFinite(rate) && rate > 0) ref.playbackRate = rate;
  if (tgt) syncRefToTarget(tgt.currentTime || 0, true);
  tgt?._requestAutoProxy?.();
  ref?._requestAutoProxy?.();
  if (tgt && !tgt.paused && !tgt.ended && ref) {
   const expected = (tgt.currentTime || 0) + syncOffsetSec;
   if (Number.isFinite(ref.duration) && expected >= -0.02 && expected < ref.duration - 0.03) {
    ref.play().catch(()=>{});
   }
  }
 } else {
  referencePlayer()?.pause();
  if (!quiet) note('已关闭双屏同步播放');
 }
}
refSyncBtn.onclick = () => setSyncCompare(!syncCompareEnabled);
refAlignBtn.onclick = () => alignSyncOffset();
refAlignBtn.ondblclick = e => { e.preventDefault(); setSyncOffset(0, true); note('已恢复 0 秒起点对齐'); };
window.R2VSyncCompare = {
 isEnabled: () => syncCompareEnabled,
 isActive: isSyncCompareActive,
 setEnabled: setSyncCompare,
 getOffset: () => syncOffsetSec,
 setOffset: setSyncOffset,
 alignNow: alignSyncOffset,
 refreshUi: refreshSyncCompareUi,
};

const baseSeek = seek;
seek = function(at) {
 baseSeek(at);
 if (isSyncCompareActive()) {
  referencePlayer()?.pause();
  syncRefToTarget(target()?.currentTime || 0, true);
 }
};

const baseTogglePlay = togglePlay;
togglePlay = async function() {
 if (!isSyncCompareActive()) return baseTogglePlay();
 const v = target(), ref = referencePlayer();
 if (!v) return;
 try {
  if (v.paused) {
   const rate = Number($('speed')?.value || v.playbackRate || 1);
   if (Number.isFinite(rate) && rate > 0) {
    v.playbackRate = rate;
    if (ref) ref.playbackRate = rate;
   }
   const expected = (v.currentTime || 0) + syncOffsetSec;
   if (ref && Number.isFinite(ref.duration) && ref.duration > 0) {
    try { ref.currentTime = Math.max(0, Math.min(ref.duration, expected)); } catch (_) {}
   }
   const jobs = [v.play()];
   if (ref && Number.isFinite(ref.duration) && expected >= -0.02 && expected < ref.duration - 0.03) {
    jobs.push(ref.play().catch(()=>{}));
   }
   await Promise.all(jobs);
  } else {
   v.pause();
   ref?.pause();
   syncRefToTarget(v.currentTime || 0, true);
  }
  syncPlayer();
  syncReference();
 } catch (_) {
  note('播放未成功，请检查本地视频格式。');
 }
};
$('play').onclick = togglePlay;

const baseToggleRef = toggleRef;
toggleRef = async function() {
 if (isSyncCompareActive()) return togglePlay();
 return baseToggleRef();
};
$('ref-play').onclick = toggleRef;

let lastRefClockText = '', lastRefPlayText = '', lastRefMax = -1, refRafId = 0;
syncReference = function() {
 const update = () => {
  refRafId = 0;
  const v = $('reference-stage')?.querySelector('video,audio');
  if (!v) {
   if (lastRefClockText !== '') { lastRefClockText = ''; refClock.textContent = ''; }
   return;
  }
  const dur = Number.isFinite(v.duration) ? v.duration : 0;
  if (dur !== lastRefMax) { lastRefMax = dur; $('ref-seek').max = dur; }
  if (!$('ref-seek').dataset.scrubbing) $('ref-seek').value = v.currentTime || 0;
  const playLabel = v.paused ? '播放' : '暂停';
  if (playLabel !== lastRefPlayText) { lastRefPlayText = playLabel; $('ref-play').textContent = playLabel; }
  const clockStr = (v.currentTime || 0).toFixed(3) + ' / ' + (Number.isFinite(v.duration) ? v.duration.toFixed(3) : '—') + ' 秒';
  if (clockStr !== lastRefClockText) { lastRefClockText = clockStr; refClock.textContent = clockStr; }
 };
 if (typeof requestAnimationFrame === 'function' && referencePlayer() && !referencePlayer().paused) {
  if (!refRafId) refRafId = requestAnimationFrame(update);
 } else {
  if (refRafId) { cancelAnimationFrame(refRafId); refRafId = 0; }
  update();
 }
};
// Hide reference transport bar for static images so it does not waste vertical height.
const openReferenceBase=openAsset;openAsset=function(i){openReferenceBase(i);if(reference>=0){const a=task().assets[reference];const timed=a.role==='video'||a.role==='audio';$('reference-controls').hidden=!timed;$('ref-play').hidden=$('ref-seek').hidden=!timed;lastRefClockText='读取时长…';refClock.textContent=timed?'读取时长…':'';refreshSyncCompareUi();}};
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
// Marker ticks stay lightweight inside the seek track; no hover video-frame popup.
$('lane').addEventListener('dblclick',e=>{const pin=e.target.closest('.pin');if(!pin)return;const mark=task().marks[[...$('lane').children].indexOf(pin)],v=target();if(mark&&v){loopStart.value=Math.max(0,mark.at-.6).toFixed(3);loopEnd.value=Math.min(v.duration,mark.at+.8).toFixed(3);note('复播区间已设定');}});
renderTasks();renderDocs();syncPlayer();
