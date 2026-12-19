/* Direct media import: visible actions, multi-file selection and native drops. */
(()=>{
 const match=window.R2VImportMatch;let picking=false,opener=null,planRows=[],planOwner=null;
 const drops=new Map();
 const progress=document.createElement('div');progress.className='local-import-progress';progress.hidden=true;progress.setAttribute('role','status');document.body.append(progress);
 function tell(text){progress.textContent=text;progress.hidden=false;note(text)}
 function check(){if(picking)throw Error('上一批文件正在处理');if(snapshot.busy||snapshot.transferring)throw Error('请先停止抓取，等待当前文件处理完成后导入');if(!current)throw Error('先选择一道任务')}
 const taskById=id=>tasks.find(t=>t.id===id);
 const taskName=id=>{const t=taskById(id);return t?(t.row+' · '+t.name):'原题目'};
 function press(button,fn){button.addEventListener('pointerdown',e=>e.stopPropagation());button.onclick=e=>{e.stopPropagation();fn()}}
 async function refresh(){await reload();if(pollBusy)await new Promise(resolve=>setTimeout(resolve,160));await reload()}
 async function openLink(owner,asset){try{const result=await api('open_asset_link',{task:owner,asset:asset.id});tell(result.message)}catch(e){tell(e.message)}}
 async function commit(owner,rows){
  if(picking)return;picking=true;queueRequested=false;updateZone();const title=taskName(owner);let done=0;const failures=[];
  try{
   for(const row of rows){
    progress.hidden=false;progress.textContent=title+' · 正在导入 '+(done+failures.length+1)+' / '+rows.length+' · '+row.name;
    try{await api(row.replace?'replace_local_asset':'import_local_asset',{task:owner,asset:row.asset,path:row.path});done++}catch(e){failures.push(row.name+'：'+e.message)}
    await refresh();
   }
   tell(title+' · 已导入 '+done+' 份'+(failures.length?'，'+failures.length+' 份未完成':'，可以直接核对'));
   if(failures.length){progress.textContent+='。'+failures.join('；');progress.title=failures.join('\n')}else progress.title='';
  }finally{picking=false;updateZone();if(!detail.hidden)drawDetail()}
 }
 async function importAsset(owner,assetId,replace=false){
  try{if(replace&&window.R2VMediaTools?.prepareChange)await window.R2VMediaTools.prepareChange();check();const asset=taskById(owner)?.assets.find(a=>a.id===assetId);if(!asset||asset.ready&&!replace)throw Error('此素材已经就绪，或原任务已变化');queueRequested=false;picking=true;
   let path;try{path=await window.pywebview.api.pick_media_file()}finally{picking=false}
   if(!path){tell('已取消选择');return}await commit(owner,[{path,name:match.leaf(path),asset:assetId,replace}]);
  }catch(e){picking=false;tell(e.message||'导入未完成，原文件保留')}
 }
 const mapLayer=document.createElement('div');mapLayer.className='local-map-layer';mapLayer.hidden=true;
 mapLayer.innerHTML='<section class="local-map-card" role="dialog" aria-modal="true" aria-labelledby="local-map-title"><header><div><h2 id="local-map-title">确认素材对应</h2><p class="local-map-subtitle"></p></div><button aria-label="关闭素材分配">×</button></header><div class="local-map-rows"></div><p class="local-map-error" role="alert"></p><footer><button data-map="cancel">取消</button><button data-map="import" class="primary">导入</button></footer></section>';document.body.append(mapLayer);
 function closeMap(){mapLayer.hidden=true;opener?.focus()}
 mapLayer.querySelector('[aria-label="关闭素材分配"]').onclick=closeMap;mapLayer.querySelector('[data-map=cancel]').onclick=closeMap;mapLayer.onclick=e=>{if(e.target===mapLayer)closeMap()};
 function mapState(){const assigned=planRows.filter(r=>r.asset&&!r.ignored),ids=assigned.map(r=>r.asset),duplicate=new Set(ids).size!==ids.length;const button=mapLayer.querySelector('[data-map=import]');button.textContent='导入 '+assigned.length+' 份';button.disabled=!assigned.length||duplicate;mapLayer.querySelector('.local-map-error').textContent=duplicate?'同一个素材位置只能分配一份文件。':''}
 function showMap(owner,rows){
  planOwner=owner;planRows=rows;mapLayer.hidden=false;mapLayer.querySelector('.local-map-subtitle').textContent=taskName(owner)+' · 只有对应不明确的文件需要你指定位置。';
  const host=mapLayer.querySelector('.local-map-rows');host.replaceChildren();const assets=taskById(owner)?.assets||[];
  for(const row of rows){const node=document.createElement('div');node.className='local-map-row';const label=document.createElement('label'),name=document.createElement('strong'),hint=document.createElement('small');name.textContent=row.name;hint.textContent=row.reason;label.append(name,hint);const select=document.createElement('select');select.setAttribute('aria-label',row.name+' 对应素材');const empty=document.createElement('option');empty.value='';empty.textContent=row.ignored?'已就绪 · 跳过':'暂不导入';select.append(empty);
   for(const a of assets.filter(a=>!a.ready&&match.assetKind(a)===row.kind)){const option=document.createElement('option');option.value=a.id;option.textContent=a.label+' · '+a.name;select.append(option)}select.value=row.asset;select.disabled=row.ignored||!row.kind;select.onchange=()=>{row.asset=select.value;mapState()};label.append(select);node.append(label);host.append(node)}
  mapState();(mapLayer.querySelector('select:not(:disabled)')||mapLayer.querySelector('button')).focus();
 }
 mapLayer.querySelector('[data-map=import]').onclick=async()=>{const rows=planRows.filter(r=>r.asset&&!r.ignored),owner=planOwner;try{check();closeMap();await commit(owner,rows)}catch(e){tell(e.message)}};
 async function acceptPaths(owner,paths,assetId=null){
  try{check();const t=taskById(owner);if(!t)throw Error('原任务已不在列表中，请重新选择');
   if(paths.length>1)assetId=null;
   if(assetId){const asset=t.assets.find(a=>a.id===assetId);if(!asset||asset.ready)throw Error('此素材已就绪，未替换现有文件');await commit(owner,[{path:paths[0],name:match.leaf(paths[0]),asset:assetId}]);return}
   const rows=match.plan(paths,t.assets);if(!rows.length){tell('已取消选择');return}const relevant=rows.filter(r=>!r.ignored);
   if(!relevant.length){tell('这些素材已经就绪，无须重复导入');return}
   if(relevant.every(r=>r.asset))await commit(owner,relevant);else showMap(owner,rows);
  }catch(e){tell(e.message||'导入未完成')}
 }
 async function chooseFiles(button){
  try{check();opener=button;const owner=current;queueRequested=false;picking=true;
   let paths;try{paths=await window.pywebview.api.pick_media_files()}finally{picking=false}
   await acceptPaths(owner,paths||[]);
  }catch(e){picking=false;tell(e.message||'未打开文件选择器')}
 }
 const detail=document.createElement('div');detail.className='local-entry-layer';detail.hidden=true;
 detail.innerHTML='<section class="local-entry-card" role="dialog" aria-modal="true" aria-labelledby="local-entry-title"><header><div><h2 id="local-entry-title">素材明细</h2><p>可以逐项补入；飞书附件也可在浏览器登录后下载。</p></div><button aria-label="关闭本地素材导入">×</button></header><div class="local-entry-list"></div><div class="local-entry-message" role="status"></div></section>';document.body.append(detail);
 const closeDetail=()=>{detail.hidden=true;opener?.focus()};detail.querySelector('[aria-label="关闭本地素材导入"]').onclick=closeDetail;detail.onclick=e=>{if(e.target===detail)closeDetail()};
 function buttons(host,owner,asset){const file=document.createElement('button');file.className='local-import-file';file.textContent='导入';press(file,()=>importAsset(owner,asset.id));const link=document.createElement('button');link.className='local-open-link';link.textContent=asset.source_site==='飞书'?'飞书打开':'浏览器打开';press(link,()=>openLink(owner,asset));host.append(file,link)}
 function drawDetail(){const host=detail.querySelector('.local-entry-list');host.replaceChildren();const owner=current;for(const asset of task().assets){const row=document.createElement('div');row.className='local-entry-row';const text=document.createElement('div');text.className='local-entry-description';const title=document.createElement('strong'),description=document.createElement('small');title.textContent=asset.label+' · '+asset.name;description.textContent=asset.error||asset.status||'';text.append(title,description);const controls=document.createElement('div');controls.className='local-entry-actions';if(!asset.ready)buttons(controls,owner,asset);else controls.textContent='已就绪';row.append(text,controls);host.append(row)}}
 function openDetail(button){opener=button;detail.hidden=false;drawDetail();detail.querySelector('button').focus()}
 const homeButton=document.createElement('button');homeButton.className='local-entry-open';homeButton.textContent='导入素材…';homeButton.onclick=()=>chooseFiles(homeButton);document.querySelector('.panel.mats .phead').append(homeButton);
 const reviewButton=document.createElement('button');reviewButton.className='local-entry-open';reviewButton.textContent='导入素材…';reviewButton.onclick=()=>chooseFiles(reviewButton);document.querySelector('.reference-navigation').append(reviewButton);
 const zone=document.createElement('div');zone.className='local-import-zone';zone.dataset.importZone='';zone.tabIndex=0;zone.setAttribute('role','button');zone.setAttribute('aria-label','选择多个本地素材，或将文件拖到这里');zone.innerHTML='<span class="import-zone-symbol" aria-hidden="true">＋</span><div><strong>把本题素材拖到这里</strong><small>也可点击选择多份文件，文件名对应后直接补入</small></div><span class="import-zone-count"></span>';$('assets').before(zone);zone.onclick=()=>chooseFiles(homeButton);zone.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();chooseFiles(homeButton)}};
 const detailsButton=document.createElement('button');detailsButton.className='local-entry-details';detailsButton.textContent='素材明细';detailsButton.onclick=()=>openDetail(detailsButton);document.querySelector('.panel.mats .phead').append(detailsButton);
 function updateZone(){const t=task(),missing=t.assets.filter(a=>!a.ready).length;homeButton.disabled=reviewButton.disabled=!current||picking;detailsButton.disabled=!current;zone.classList.toggle('import-working',picking);zone.querySelector('.import-zone-count').textContent=picking?'导入中…':missing?'待补 '+missing+' 份':current?'素材齐全':'先选择题目';zone.setAttribute('aria-disabled',String(!current||picking))}
 function destination(event){const slot=event.target.closest?.('[data-import-asset]');return {owner:slot?.dataset.importOwner||current,asset:slot?.dataset.importAsset||null,node:slot||event.target.closest?.('[data-import-zone],#review-assets,#target-stage,#reference-stage')||zone}}
 function hasFiles(event){return [...(event.dataTransfer?.types||[])].includes('Files')}
 let dragNode=null;
 function clearDrag(){dragNode?.classList.remove('local-drop-active');dragNode=null}
 document.addEventListener('dragover',e=>{if(!hasFiles(e))return;e.preventDefault();const dest=destination(e),ok=!!dest.owner&&!picking&&!snapshot.busy&&!snapshot.transferring;e.dataTransfer.dropEffect=ok?'copy':'none';if(dragNode!==dest.node)clearDrag();if(ok){dragNode=dest.node;dragNode.classList.add('local-drop-active')}});
 document.addEventListener('dragleave',e=>{if(!e.relatedTarget||!dragNode?.contains(e.relatedTarget))clearDrag()});
 document.addEventListener('drop',e=>{if(!hasFiles(e))return;e.preventDefault();clearDrag();const dest=destination(e),stamp=String(e.timeStamp);drops.set(stamp,{owner:dest.owner,asset:dest.asset});setTimeout(()=>drops.delete(stamp),15000)},true);
 window.R2VImport={importAsset,replaceAsset:(owner,id)=>importAsset(owner,id,true),isBusy:()=>picking,receiveDrop:payload=>{const key=String(payload.stamp),context=drops.get(key);drops.delete(key);if(!context)return;if(!payload.paths?.length){tell('没有读取到本地文件，请点击“导入素材…”选择');return}acceptPaths(context.owner,payload.paths,context.asset)}};
 const previousHome=renderHome;renderHome=function(){previousHome();const owner=current;for(const [i,node] of [...$('assets').querySelectorAll('.mat')].entries()){const a=task().assets[i];if(!a)continue;node.dataset.importAsset=a.id;node.dataset.importOwner=owner;if(!a.ready){const actions=document.createElement('div');actions.className='asset-local-entry';buttons(actions,owner,a);node.append(actions)}}updateZone()};
 const previousReview=renderReview;renderReview=function(...args){previousReview(...args);const owner=current;for(const [i,node] of [...$('review-assets').querySelectorAll('.refcard')].entries()){const a=task().assets[i];if(!a)continue;node.dataset.importAsset=a.id;node.dataset.importOwner=owner;if(!a.ready){const add=document.createElement('span');add.className='ref-import-prompt';add.textContent='＋ 导入';node.append(add);node.onclick=()=>importAsset(owner,a.id)}node.oncontextmenu=e=>{e.preventDefault();context(e,[['导入此项',()=>importAsset(owner,a.id)],[a.source_site==='飞书'?'在飞书中打开':'浏览器打开',()=>openLink(owner,a)],['素材明细',()=>openDetail(reviewButton)]])}}updateZone()};
 const previousMount=mountMedia;mountMedia=function(host,asset,...args){previousMount(host,asset,...args);if(!asset)return;const owner=current;host.dataset.importAsset=asset.id;host.dataset.importOwner=owner;if(!asset.ready){const b=document.createElement('button');b.className='empty-import-button';b.textContent='＋ 导入'+asset.label;b.onclick=()=>importAsset(owner,asset.id);host.querySelector('.placeholder')?.append(document.createElement('br'),b)}};
 $('assets').addEventListener('pointerdown',e=>{if(e.target.closest('button,a,input,select'))e.stopPropagation()},true);
 document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='o'&&$('dialog-layer').hidden&&mapLayer.hidden&&detail.hidden){e.preventDefault();chooseFiles(homeButton)}});
 for(const layer of [mapLayer,detail])layer.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Escape'){layer===mapLayer?closeMap():closeDetail()}if(e.key==='Tab'){const items=[...layer.querySelectorAll('button,select')].filter(n=>!n.disabled),first=items[0],last=items.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}}});
 renderHome();if(page==='review')renderReview(false);
})();
