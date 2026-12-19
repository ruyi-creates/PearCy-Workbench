/* One task library for both lists; fast manuscript and reference navigation. */
(()=>{
 'use strict';
 let dragging=null,libraryTab='active',libraryOpener=null,referenceScroll=0,lastReferenceTask=null;
 const rowLabel=t=>String(t.row||t.display||t.sample||t.name||'');
 const title=t=>rowLabel(t)+' · '+(t.name||t.sample||'');
 const layer=document.createElement('div');layer.className='library-layer';layer.hidden=true;
 layer.innerHTML='<section class="library-card" role="dialog" aria-modal="true" aria-labelledby="library-heading"><header><div><h2 id="library-heading">管理任务</h2><p>归档保留文件；拖动任务或用上下移调整两处列表顺序。</p></div><button aria-label="关闭任务管理">×</button></header><nav class="library-tabs" aria-label="任务分组"></nav><div class="library-list"></div><div class="library-message" role="status"></div></section>';
 document.body.append(layer);
 const message=layer.querySelector('.library-message');
 function closeLibrary(){layer.hidden=true;libraryOpener?.focus()}
 layer.querySelector('[aria-label="关闭任务管理"]').onclick=closeLibrary;
 layer.addEventListener('click',e=>{if(e.target===layer)closeLibrary()});
 layer.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Escape')closeLibrary();if(e.key==='Tab'){const items=[...layer.querySelectorAll('button,input')].filter(n=>!n.disabled),first=items[0],last=items.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}}});
 async function flushDraft(){if(editing)saveEdit();clearTimeout(draftTimer);for(const [id,text] of [...dirtyDrafts])await persistDraft(id,text);await flushSections();await Promise.all([...persisting.values()]);if(dirtyDrafts.size||dirtyMarks.size||dirtySections.size)throw Error('稿件尚未保存，请等待保存完成后重试')}
 async function execute(action,id,data={}){
  if(['task_archive','task_trash','task_purge'].includes(action))await flushDraft();
  const result=await api(action,{task:id,...data});
  // Obtain the committed snapshot even if the periodic poll is in flight.
  await reload();if(pollBusy)await new Promise(resolve=>setTimeout(resolve,160));await reload();
  if(!layer.hidden)drawLibrary();note(result.message||'已完成');return result;
 }
 const confirmLayer=document.createElement('div');confirmLayer.className='library-confirm';confirmLayer.hidden=true;document.body.append(confirmLayer);
 function confirmDelete(t,permanent=false){
  confirmLayer.replaceChildren();const card=document.createElement('section');card.className='library-confirm-card';card.setAttribute('role','dialog');card.setAttribute('aria-modal','true');card.setAttribute('aria-label',permanent?'永久删除任务':'删除任务');
  const heading=document.createElement('h3');heading.textContent=(permanent?'永久删除 ':'删除 ')+title(t)+'？';
  const copy=document.createElement('p');copy.textContent=permanent?'将删除此题的本地文件夹、素材和稿件记录，无法撤销。':'此题会从抓取台和核对台同时消失，文件暂时保留，可在回收站恢复。';
  const footer=document.createElement('div'),cancel=document.createElement('button'),ok=document.createElement('button');cancel.textContent='取消';ok.textContent=permanent?'永久删除本地文件':'移入回收站';ok.className='danger';footer.append(cancel,ok);card.append(heading,copy);
  if(permanent&&t.folder){const path=document.createElement('p');path.className='confirm-path';path.textContent=t.folder;card.append(path)}
  card.append(footer);confirmLayer.append(card);confirmLayer.hidden=false;cancel.focus();
  cancel.onclick=()=>{confirmLayer.hidden=true};
  ok.onclick=async()=>{ok.disabled=true;try{await execute(permanent?'task_purge':'task_trash',t.id,{confirm:permanent});confirmLayer.hidden=true}catch(error){copy.textContent=error.message}finally{ok.disabled=false}};
  card.onkeydown=e=>{e.stopPropagation();if(e.key==='Escape'){confirmLayer.hidden=true}if(e.key==='Tab'){e.preventDefault();(document.activeElement===cancel?ok:cancel).focus()}};
 }
 function menu(t,e){e.preventDefault();context(e,[['修改行号 / 备注',()=>editRow(t)],['打开题目文件夹',()=>execute('library_folder',t.id).catch(e=>note(e.message))],['导出本题任务包',()=>run('export_task',{task:t.id}).catch(()=>{})],['上移',()=>move(t.id,-1)],['下移',()=>move(t.id,1)],['归档（保留文件）',()=>execute('task_archive',t.id).catch(e=>note(e.message))],['删除到回收站',()=>confirmDelete(t)]])}
 async function reorder(order){try{await execute('task_reorder',null,{order})}catch(e){note(e.message)}}
 function move(id,delta){const order=tasks.map(t=>t.id),from=order.indexOf(id),to=Math.max(0,Math.min(order.length-1,from+delta));if(from<0||from===to)return;order.splice(to,0,order.splice(from,1)[0]);reorder(order)}
 const batchSelected=new Set();let batchBusy=false;
 function confirmBatchDelete(ids){
  confirmLayer.replaceChildren();const card=document.createElement('section');card.className='library-confirm-card';card.setAttribute('role','dialog');card.setAttribute('aria-modal','true');
  const heading=document.createElement('h3');heading.textContent='删除选中的 '+ids.length+' 道任务？';const copy=document.createElement('p');copy.textContent='移入回收站，抓取台与核对台同步移除；素材和稿件保留，可恢复。';
  const cancel=document.createElement('button');cancel.textContent='取消';const ok=document.createElement('button');ok.textContent='移入回收站';ok.className='danger';cancel.onclick=()=>{if(!batchBusy)confirmLayer.hidden=true;};
  ok.onclick=async()=>{if(batchBusy)return;batchBusy=true;ok.disabled=true;cancel.disabled=true;let done=0;try{await window.__r2vQualityFlush?.();await flushDraft();for(const id of ids){await execute('task_trash',id);batchSelected.delete(id);done++;copy.textContent='已处理 '+done+' / '+ids.length;}confirmLayer.hidden=true;note('已移入回收站 '+done+' 道任务');}catch(error){copy.textContent='已处理 '+done+' / '+ids.length+'；剩余未删除：'+error.message;ok.textContent='重试未完成项';ids=ids.slice(done);}finally{batchBusy=false;ok.disabled=false;cancel.disabled=false;drawLibrary();}};
  card.append(heading,copy,cancel,ok);confirmLayer.append(card);confirmLayer.hidden=false;cancel.focus();
 }
 function drawLibrary(){
  const groups={active:tasks,archived:snapshot.archived_tasks||[],trashed:snapshot.trashed_tasks||[]},labels={active:'进行中',archived:'已归档',trashed:'回收站'};
  const nav=layer.querySelector('.library-tabs');nav.replaceChildren();for(const key of Object.keys(groups)){const b=document.createElement('button');b.textContent=labels[key]+' '+groups[key].length;b.classList.toggle('on',key===libraryTab);b.setAttribute('aria-pressed',String(key===libraryTab));b.onclick=()=>{if(batchBusy)return;batchSelected.clear();libraryTab=key;drawLibrary()};nav.append(b)}
  let batchBar=layer.querySelector('.library-batch');if(!batchBar){batchBar=document.createElement('div');batchBar.className='library-batch';nav.after(batchBar);}batchBar.replaceChildren();
  const visible=groups[libraryTab];const valid=new Set(visible.map(t=>t.id));for(const id of batchSelected)if(!valid.has(id))batchSelected.delete(id);
  const all=document.createElement('button');all.textContent='全选';all.disabled=batchBusy||libraryTab==='trashed'||!visible.length;all.onclick=()=>{visible.forEach(t=>batchSelected.add(t.id));drawLibrary();};
  const clear=document.createElement('button');clear.textContent='取消选择';clear.disabled=batchBusy||!batchSelected.size;clear.onclick=()=>{batchSelected.clear();drawLibrary();};
  const count=document.createElement('span');count.className='library-selected-count';count.textContent='已选 '+batchSelected.size+' 题';
  const remove=document.createElement('button');remove.className='library-batch-delete';remove.textContent='批量删除';remove.disabled=batchBusy||!batchSelected.size||libraryTab==='trashed';remove.onclick=()=>confirmBatchDelete([...batchSelected]);batchBar.append(all,clear,count,remove);batchBar.hidden=libraryTab==='trashed';
  const list=layer.querySelector('.library-list'),scroll=list.scrollTop;list.replaceChildren();message.textContent='';
  if(!groups[libraryTab].length){const empty=document.createElement('p');empty.className='library-empty';empty.textContent='这里暂无任务';list.append(empty)}
  for(const t of groups[libraryTab]){
   const row=document.createElement('div');row.className='library-row';row.dataset.taskKey=t.id;
   if(libraryTab!=='trashed'){const check=document.createElement('input');check.type='checkbox';check.className='library-batch-check';check.checked=batchSelected.has(t.id);check.disabled=batchBusy;check.setAttribute('aria-label','选择任务 '+rowLabel(t));check.onchange=()=>{check.checked?batchSelected.add(t.id):batchSelected.delete(t.id);drawLibrary();};row.append(check);}
   const text=document.createElement('div');text.className='library-row-title';const strong=document.createElement('strong');strong.textContent=title(t);const detail=document.createElement('small');detail.textContent=(t.ready||0)+'/'+(t.total||0)+' 素材'+(t.folder?' · '+t.folder:'');text.append(strong,detail);row.append(text);
   const controls=document.createElement('div');controls.className='library-row-actions';
   const add=(label,fn,disabled=false)=>{const b=document.createElement('button');b.textContent=label;b.disabled=disabled;b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){message.textContent=e.message}finally{b.disabled=disabled}};controls.append(b)};
   add('改行号',()=>{closeLibrary();editRow(t)});
   add('文件夹',()=>execute('library_folder',t.id),!t.folder);
   if(libraryTab==='active'){add('上移',()=>move(t.id,-1));add('下移',()=>move(t.id,1));add('归档',()=>execute('task_archive',t.id));add('删除',()=>confirmDelete(t))}
   else{add('恢复',()=>execute('task_restore',t.id));if(libraryTab==='archived')add('删除',()=>confirmDelete(t));else add('永久删除',()=>confirmDelete(t,true),!!snapshot.busy)}
   row.append(controls);list.append(row);
  }
  list.scrollTop=scroll;
 }
 function openLibrary(opener,tab='active'){libraryOpener=opener;libraryTab=tab;layer.hidden=false;drawLibrary();layer.querySelector('[aria-label="关闭任务管理"]').focus()}
 function managementButton(parent,label){const b=document.createElement('button');b.className='task-management-button';b.textContent=label;b.onclick=()=>openLibrary(b);parent.append(b);return b}
 managementButton(document.querySelector('.panel.tasks .phead'),'管理任务');
 const homeRowButton=document.createElement('button');homeRowButton.className='task-row-edit';homeRowButton.textContent='补/改行号';homeRowButton.onclick=()=>{if(current)editRow(task())};document.querySelector('.panel.tasks .phead').append(homeRowButton);
 const railTools=document.createElement('div');railTools.className='task-rail-tools';managementButton(railTools,'管理');taskRail.prepend(railTools);
 const reviewTools=document.createElement('div');reviewTools.className='task-current-actions';
 for(const [label,action] of [['归档','task_archive'],['删除','task_trash']]){const b=document.createElement('button');b.textContent=label;b.onclick=()=>{const t=task();if(!t.id)return;if(action==='task_trash')confirmDelete(t);else execute(action,t.id).catch(e=>note(e.message))};reviewTools.append(b)}
 const reviewRowButton=document.createElement('button');reviewRowButton.className='task-row-edit';reviewRowButton.textContent='补/改行号';reviewRowButton.onclick=()=>{if(current)editRow(task())};reviewTools.append(reviewRowButton);
 document.querySelector('.review-head').append(reviewTools);

 function startDrag(event,id,node){
  if(event.button!==0)return;event.preventDefault();event.stopPropagation();node.setPointerCapture(event.pointerId);
  dragging={id,pointer:event.pointerId,startX:event.clientX,startY:event.clientY,node,target:null,after:false,moved:false};
 }
 function dragMove(event){
  if(!dragging||event.pointerId!==dragging.pointer)return;
  const drag=dragging;if(!drag.moved&&Math.hypot(event.clientX-drag.startX,event.clientY-drag.startY)<5)return;
  if(!drag.moved){drag.moved=true;drag.ghost=document.createElement('div');drag.ghost.className='task-sort-ghost';drag.ghost.textContent=title(tasks.find(t=>t.id===drag.id)||{row:drag.id});document.body.append(drag.ghost);document.body.classList.add('task-sorting')}
  drag.ghost.style.left=(event.clientX+14)+'px';drag.ghost.style.top=(event.clientY+12)+'px';
  const hit=document.elementFromPoint(event.clientX,event.clientY)?.closest('[data-task-key]');
  document.querySelectorAll('.task-drop-before,.task-drop-after').forEach(n=>n.classList.remove('task-drop-before','task-drop-after'));
  if(hit&&hit.dataset.taskKey!==drag.id&&tasks.some(t=>t.id===hit.dataset.taskKey)){drag.target=hit.dataset.taskKey;const box=hit.getBoundingClientRect();drag.after=event.clientY>box.top+box.height/2;hit.classList.add(drag.after?'task-drop-after':'task-drop-before')}
  const scroll=hit?.closest('.review-task-rail,.tasklist')||drag.node.closest('.review-task-rail,.tasklist');if(scroll){const r=scroll.getBoundingClientRect();if(event.clientY<r.top+32)scroll.scrollTop-=14;if(event.clientY>r.bottom-32)scroll.scrollTop+=14}
 }
 function finishDrag(event,cancel=false){
  if(!dragging||event.pointerId!==dragging.pointer)return;const drag=dragging;dragging=null;drag.ghost?.remove();document.body.classList.remove('task-sorting');document.querySelectorAll('.task-drop-before,.task-drop-after').forEach(n=>n.classList.remove('task-drop-before','task-drop-after'));
  if(drag.node.hasPointerCapture(event.pointerId))drag.node.releasePointerCapture(event.pointerId);
  if(!cancel&&drag.moved&&drag.target){const order=tasks.map(t=>t.id).filter(id=>id!==drag.id),at=order.indexOf(drag.target)+(drag.after?1:0);order.splice(at,0,drag.id);reorder(order)}else renderTasks();
 }
 const previousTasks=renderTasks;
 renderTasks=function(){
  if(dragging)return;
  const railScroll=taskRail.scrollTop,homeScroll=$('tasks').scrollTop;previousTasks();taskRail.prepend(railTools);
  const wire=(nodes)=>nodes.forEach((node,i)=>{const t=tasks[i];if(!t)return;node.dataset.taskKey=t.id;node.title='双击或按 F2 修改行号；拖动图标调整顺序';node.oncontextmenu=e=>menu(t,e);node.ondblclick=e=>{if(e.target.closest('.task-sort-grip'))return;e.preventDefault();e.stopPropagation();editRow(t)};node.addEventListener('keydown',e=>{if(e.key==='F2'){e.preventDefault();e.stopPropagation();editRow(t)}if(e.altKey&&['ArrowUp','ArrowDown'].includes(e.key)){e.preventDefault();e.stopPropagation();move(t.id,e.key==='ArrowUp'?-1:1)}});
   const grip=document.createElement('span');grip.className='task-sort-grip';grip.textContent='⠿';grip.title='拖动排序，或按 Alt + 上下键';grip.setAttribute('role','button');grip.setAttribute('aria-label','拖动排序 '+t.row);grip.tabIndex=0;grip.onpointerdown=e=>startDrag(e,t.id,grip);grip.onpointermove=dragMove;grip.onpointerup=e=>finishDrag(e);grip.onpointercancel=e=>finishDrag(e,true);grip.onlostpointercapture=e=>finishDrag(e,true);grip.onclick=e=>e.stopPropagation();node.prepend(grip);
  });
  wire([...$('tasks').querySelectorAll('.task')]);wire([...taskRail.children].filter(n=>n.tagName==='BUTTON'));
  taskRail.scrollTop=railScroll;$('tasks').scrollTop=homeScroll;if(!layer.hidden)drawLibrary();
  reviewTools.querySelectorAll('button').forEach(b=>b.disabled=!current);
  homeRowButton.disabled=!current;
 };

 // A visible native scrollbar plus page controls and a draggable read progress.
 const docTools=document.createElement('div');docTools.className='document-navigation';
 docTools.innerHTML='<button data-scroll="top" title="到稿件顶部">顶部</button><button data-scroll="up">上页</button><input type="range" min="0" max="100" step="0.1" value="0" aria-label="稿件阅读进度"><span class="document-percent">0%</span><button data-scroll="down">下页</button><button data-scroll="bottom" title="到稿件底部">底部</button>';
 $('review-doc').after(docTools);
 const sectionHost=$('sections-doc');
 function surface(){const quality=$('r2v-quality');if(quality&&!quality.hidden)return docMode==='quality_opinion'?$('quality-opinion'):$('quality-page');return (sectionHost&&!sectionHost.hidden)?sectionHost:($('review-doc').querySelector('textarea')||$('review-doc'))}
 const docRange=docTools.querySelector('input'),percent=docTools.querySelector('.document-percent');
 function syncDocument(){const node=surface(),max=Math.max(0,node.scrollHeight-node.clientHeight),value=max?Math.max(0,Math.min(100,node.scrollTop/max*100)):0;docRange.value=value;docRange.disabled=!max;percent.textContent=Math.round(value)+'%';docRange.setAttribute('aria-valuetext',percent.textContent)}
 docRange.oninput=()=>{const node=surface();node.scrollTop=Math.max(0,node.scrollHeight-node.clientHeight)*(Number(docRange.value)/100);syncDocument()};
 docTools.querySelectorAll('[data-scroll]').forEach(b=>b.onclick=()=>{const node=surface(),max=node.scrollHeight-node.clientHeight,mode=b.dataset.scroll;node.scrollTop=mode==='top'?0:mode==='bottom'?max:Math.max(0,Math.min(max,node.scrollTop+node.clientHeight*.85*(mode==='up'?-1:1)));syncDocument()});
 document.addEventListener('scroll',event=>{if(event.target.matches?.('#quality-page,#quality-opinion'))syncDocument()},true);document.addEventListener('input',event=>{if(event.target.matches?.('#quality-page,#quality-opinion'))requestAnimationFrame(syncDocument)},true);window.addEventListener('resize',()=>requestAnimationFrame(syncDocument)); $('review-doc').addEventListener('scroll',syncDocument,true);$('review-doc').addEventListener('input',()=>requestAnimationFrame(syncDocument),true);
 const documentObserver=new ResizeObserver(syncDocument);documentObserver.observe($('review-doc'));let observedSurface=null;
 // v4.5.2：六章核对面板也要驱动上方阅读进度横条，并保证它不再被禁用。
 if(sectionHost){sectionHost.addEventListener('scroll',syncDocument,true);sectionHost.addEventListener('input',()=>requestAnimationFrame(syncDocument),true);documentObserver.observe(sectionHost);}
 const observeEditor=()=>{const node=surface();if(node!==observedSurface){if(observedSurface&&observedSurface!==$('review-doc'))documentObserver.unobserve?.(observedSurface);observedSurface=node;if(node!==$('review-doc'))documentObserver.observe(node)}requestAnimationFrame(syncDocument)};
 new MutationObserver(observeEditor).observe($('review-doc'),{childList:true,subtree:true,characterData:true});observeEditor();
 const previousDocs=renderDocs;renderDocs=function(){previousDocs();requestAnimationFrame(syncDocument)};

 // References: drag-to-scroll, wheel scrolling, paging and an all-assets grid.
 const shelf=$('review-assets'),shelfTools=document.createElement('div');shelfTools.className='reference-navigation';
 shelfTools.innerHTML='<span class="reference-count">参考素材</span><button data-reference="prev">‹ 上一项</button><button data-reference="next">下一项 ›</button><button data-reference="left" aria-label="素材栏向左翻页">◀</button><button data-reference="right" aria-label="素材栏向右翻页">▶</button><button data-reference="all">全部素材</button>';
 shelf.before(shelfTools);
 const gridLayer=document.createElement('div');gridLayer.className='reference-grid-layer';gridLayer.hidden=true;gridLayer.innerHTML='<section class="reference-grid-card" role="dialog" aria-modal="true" aria-label="全部素材"><header><strong>全部素材 · 点击观看</strong><button aria-label="关闭全部素材">×</button></header><div class="reference-grid"></div></section>';document.body.append(gridLayer);
 gridLayer.querySelector('[aria-label="关闭全部素材"]').onclick=()=>{gridLayer.hidden=true};gridLayer.onclick=e=>{if(e.target===gridLayer)gridLayer.hidden=true};gridLayer.onkeydown=e=>{e.stopPropagation();if(e.key==='Escape')gridLayer.hidden=true};
 function choose(index){const a=task().assets[index];if(!a)return;if(a.role==='target'){closeRef();setPage('review')}else if(reference!==index)openAsset(index);gridLayer.hidden=true;const card=shelf.children[index];if(card)shelf.scrollLeft=card.offsetLeft-shelf.offsetLeft-(shelf.clientWidth-card.clientWidth)/2;updateReferenceCount()}
 function updateReferenceCount(){const refs=task().assets.filter(a=>a.role!=='target'),at=refs.indexOf(task().assets[reference]);shelfTools.querySelector('.reference-count').textContent=at<0?'素材 '+task().assets.length+' 项':'参考 '+(at+1)+' / '+refs.length}
 function grid(){const host=gridLayer.querySelector('.reference-grid');host.replaceChildren();for(const [i,a] of task().assets.entries()){const b=document.createElement('button');b.className='reference-grid-item';b.classList.toggle('selected',reference===i);if(a.role==='image'&&a.ready){const im=document.createElement('img');im.src=a.url;im.alt=a.label;im.loading='lazy';b.append(im)}else{const symbol=document.createElement('span');symbol.className='reference-type';symbol.textContent=a.role==='audio'?'♫':a.role==='target'?'目标视频':'视频';b.append(symbol)}const label=document.createElement('strong');label.textContent=a.label;const state=document.createElement('small');state.textContent=a.ready?'点击观看':a.status||'未下载';b.append(label,state);b.onclick=()=>choose(i);host.append(b)}gridLayer.hidden=false;gridLayer.querySelector('[aria-label="关闭全部素材"]').focus()}
 shelfTools.onclick=e=>{const mode=e.target.closest('[data-reference]')?.dataset.reference;if(!mode)return;if(mode==='all'){grid();return}if(mode==='left'||mode==='right'){shelf.scrollLeft+=(mode==='left'?-1:1)*shelf.clientWidth*.8;return}const indices=task().assets.flatMap((a,i)=>a.role!=='target'?[i]:[]);if(!indices.length)return;let at=indices.indexOf(reference);at=mode==='next'?(at+1)%indices.length:at<0?indices.length-1:(at-1+indices.length)%indices.length;choose(indices[at])};
 let pan=null,suppressClick=false;
 shelf.addEventListener('pointerdown',e=>{if(e.button!==0)return;pan={id:e.pointerId,x:e.clientX,left:shelf.scrollLeft,moved:false};suppressClick=false});
 shelf.addEventListener('pointermove',e=>{if(!pan||pan.id!==e.pointerId)return;const dx=e.clientX-pan.x;if(!pan.moved&&Math.abs(dx)<6)return;pan.moved=true;suppressClick=true;shelf.setPointerCapture(e.pointerId);shelf.scrollLeft=pan.left-dx;shelf.classList.add('reference-panning');e.preventDefault()});
 const stopPan=e=>{if(!pan||pan.id!==e.pointerId)return;pan=null;shelf.classList.remove('reference-panning');if(shelf.hasPointerCapture(e.pointerId))shelf.releasePointerCapture(e.pointerId)};
 shelf.addEventListener('pointerup',stopPan);shelf.addEventListener('pointercancel',stopPan);
 shelf.addEventListener('lostpointercapture',stopPan);
 shelf.addEventListener('click',e=>{if(suppressClick){e.preventDefault();e.stopImmediatePropagation();suppressClick=false}},true);
 shelf.addEventListener('wheel',e=>{if(shelf.scrollWidth<=shelf.clientWidth)return;if(Math.abs(e.deltaY)>Math.abs(e.deltaX)){e.preventDefault();shelf.scrollLeft+=e.deltaY}},{passive:false});
 const previousReview=renderReview;renderReview=function(...args){const position=current===lastReferenceTask?shelf.scrollLeft:0;previousReview(...args);shelf.scrollLeft=position;lastReferenceTask=current;shelf.querySelectorAll('img').forEach(im=>im.draggable=false);updateReferenceCount()};
 renderTasks();renderDocs();updateReferenceCount();
})();
