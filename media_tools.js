/* Persistent video correction and a separate reference viewing focus. */
(()=>{
 let swapping=false,focused=false,anchor=null,previousFocus=null;
 const referencePanel=$('reference-viewer');
 const layer=document.createElement('section');layer.className='reference-focus-layer';layer.hidden=true;layer.setAttribute('role','dialog');layer.setAttribute('aria-modal','true');layer.setAttribute('aria-label','单独放大参考视频');
 // 只保留一条工具行：关闭按钮内含 Esc 提示，不再单列无内容 header 占用画面高度。
 layer.innerHTML='<div class="reference-focus-content"></div><button class="reference-focus-close">返回并排核对 · Esc</button>';document.body.append(layer);
 function closeFocus(){if(!focused)return;anchor.parentNode.insertBefore(referencePanel,anchor);anchor.remove();anchor=null;layer.hidden=true;focused=false;previousFocus?.focus()}
 layer.querySelector('button').onclick=closeFocus;
 function focusReference(){if(focused){closeFocus();return}if(reference<0||!task().assets[reference]?.ready){note('先打开一份参考素材');return}previousFocus=document.activeElement;anchor=document.createComment('reference-player');referencePanel.before(anchor);layer.querySelector('.reference-focus-content').append(referencePanel);referencePanel.hidden=false;focused=true;layer.hidden=false;layer.querySelector('button').focus()}
 layer.onkeydown=e=>{e.stopPropagation();if(e.key==='Tab'){const nodes=[...layer.querySelectorAll('button,input')].filter(n=>!n.disabled&&!n.hidden);if(e.shiftKey&&document.activeElement===nodes[0]){e.preventDefault();nodes.at(-1).focus()}else if(!e.shiftKey&&document.activeElement===nodes.at(-1)){e.preventDefault();nodes[0].focus()}}};
 document.addEventListener('keydown',e=>{if(focused&&e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();closeFocus()}},true);
 const focusButton=document.createElement('button');focusButton.className='reference-focus-open';focusButton.textContent='放大参考';focusButton.onclick=focusReference;referencePanel.querySelector('.vlabel').append(focusButton);
 async function flush(){if(editing)saveEdit();clearTimeout(draftTimer);for(const [id,text] of [...dirtyDrafts])await persistDraft(id,text);await Promise.all([...persisting.values()]);if(dirtyMarks.size||dirtyDrafts.size)throw Error('请等待稿件和时间点保存后再互换')}
 async function perform(referenceId){if(swapping)return;const owner=current;try{
  if(snapshot.busy||snapshot.transferring||window.R2VImport?.isBusy())throw Error('请等待当前文件处理完成后互换');
  swapping=true;await flush();target()?.pause();$('reference-stage').querySelectorAll('video,audio').forEach(v=>v.pause());closeFocus();
  const result=await api('swap_video_assets',{task:owner,reference:referenceId});undo=[];dirtyMarks.delete(owner);mediaKey='';refKey='';
  await reload();if(pollBusy)await new Promise(resolve=>setTimeout(resolve,160));await reload();if(current===owner)renderReview(true);note(result.message);
 }catch(e){note(e.message)}finally{swapping=false}}
 function chooseSwap(){const t=task(),refs=t.assets.filter(a=>a.role==='video'&&a.ready),target=t.assets.find(a=>a.role==='target'&&a.ready);if(!target||!refs.length){note('先补齐目标视频和至少一份参考视频');return}const shown=t.assets[reference];if(shown?.role==='video'&&shown.ready){perform(shown.id);return}if(refs.length===1){perform(refs[0].id);return}
  showDialog('<h2>互换目标与参考视频</h2><p>选择要与目标视频互换的参考视频。原文件和稿件保留。</p><label>参考视频<select id="swap-video-choice"></select></label><div class="buttons"><button id="swap-cancel">取消</button><button id="swap-confirm">互换</button></div>',()=>{for(const a of refs){const o=document.createElement('option');o.value=a.id;o.textContent=a.label+' · '+a.name;$('swap-video-choice').append(o)}$('swap-cancel').onclick=hideDialog;$('swap-confirm').onclick=()=>{const id=$('swap-video-choice').value;hideDialog();perform(id)}})
 }
 function makeSwap(parent){const b=document.createElement('button');b.className='video-swap';b.textContent='⇄ 目标/参考';b.title='互换已放入的目标与参考视频，再点一次可换回';b.onclick=chooseSwap;parent.append(b);return b}
 const homeSwap=makeSwap(document.querySelector('.panel.mats .phead')),reviewSwap=makeSwap(document.querySelector('.review-head'));
 function decorate(){const t=task(),enabled=t.assets.some(a=>a.role==='video'&&a.ready)&&t.assets.some(a=>a.role==='target'&&a.ready);homeSwap.disabled=reviewSwap.disabled=!enabled||swapping;focusButton.hidden=reference<0;focusButton.disabled=reference<0||!t.assets[reference]?.ready;
  for(const [list,selector] of [[$('assets'),'.mat'],[$('review-assets'),'.refcard']]){for(const node of list.querySelectorAll(selector)){const index=Number(node.dataset.index??[...list.querySelectorAll(selector)].indexOf(node)),a=t.assets[index];if(!a?.ready)continue;const change=document.createElement('button');change.className='media-replace';change.textContent='更换文件…';change.onclick=e=>{e.stopPropagation();window.R2VImport.replaceAsset(current,a.id)};
    if(selector==='.mat'){if(!node.querySelector('.media-replace'))node.append(change)}else{node.oncontextmenu=e=>{e.preventDefault();context(e,[['更换文件…',()=>window.R2VImport.replaceAsset(current,a.id)],...(a.role==='video'?[['与目标视频互换',()=>perform(a.id)],['放大参考',()=>{if(reference!==index)openAsset(index);focusReference()}]]:[])])}}
  }}
 }
 const oldHome=renderHome;renderHome=function(...args){oldHome(...args);decorate()};const oldReview=renderReview;renderReview=function(...args){oldReview(...args);if(reference>=0){const a=task().assets[reference];if(a&&assetKey(a)!==refKey)mountMedia($('reference-stage'),a)}decorate()};
 const oldTask=changeTask;changeTask=async function(...args){closeFocus();return oldTask(...args)};const oldClose=closeRef;closeRef=function(...args){closeFocus();return oldClose(...args)};
 const oldOpen=openAsset;openAsset=function(...args){oldOpen(...args);focusButton.hidden=reference<0;focusButton.disabled=reference<0||!task().assets[reference]?.ready};
 const oldMark=addMark;addMark=function(...args){if(swapping)return;return oldMark(...args)};
 window.R2VMediaTools={isBusy:()=>swapping,closeFocus,prepareChange:flush};
 renderHome();if(page==='review')renderReview(false);
})();
