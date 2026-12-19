/* Native controls and local feedback. No telemetry or remote feedback service. */
(()=>{
 'use strict';
 let ready=false,closing=false,feedbackOpener=null;
 const apiBridge=()=>window.pywebview?.api;
 async function requestClose(){
  if(closing)return;closing=true;
  try{
   if(snapshot.busy||snapshot.parsing||snapshot.transferring||window.R2VImport?.isBusy())throw Error('请先停止抓取，等待当前操作完成后退出');
   clearTimeout(draftTimer);
   if(editing)saveEdit();
   for(const [id,text] of [...dirtyDrafts])await persistDraft(id,text);
   await flushSections();
   await Promise.all([...persisting.values()]);
   if(dirtyDrafts.size||dirtyMarks.size||dirtySections.size)throw Error('仍有内容待保存，请稍后重试');
   const t=task(),a=t.assets.find(x=>x.role==='target');
   if(t.id&&a)await api('save_view',{task:t.id,view:{position:target()?.currentTime??t.at??0,mediaKey:assetKey(a)}});
   await api('exit_app');
   await apiBridge().finish_close();
  }catch(error){closing=false;note(error.message||'暂时无法退出，请稍后重试')}
 }
 window.R2VClient={requestClose};
 function initialize(){
  if(ready)return;ready=true;
  const isMac=document.documentElement.dataset.platform==='darwin'||(!document.documentElement.dataset.platform&&/Mac|iPhone|iPad/i.test(navigator.platform||navigator.userAgent));
  document.body.classList.add('native-client',isMac?'platform-mac':'platform-win');
  const bar=document.querySelector('.titlebar'),brand=bar.querySelector('.brand');
  const logo=brand.querySelector('.logo'),logoImage=document.createElement('img');
  logoImage.src=location.pathname+'app-icon.png';logoImage.alt='';logo.replaceChildren(logoImage);
  // Use the OS move loop, so dragging also supports restore and edge snap.
  brand.classList.remove('pywebview-drag-region');
  const interactive='button,input,textarea,select,a,summary,details,[role="button"]';
  let grab=null;
  if(!isMac){
   bar.addEventListener('pointerdown',e=>{if(!document.body.classList.contains('native-system-drag')&&e.button===0&&!e.target.closest(interactive)){grab={x:e.screenX,y:e.screenY};bar.setPointerCapture(e.pointerId)}});
   bar.addEventListener('lostpointercapture',()=>grab=null);
   window.addEventListener('pointerup',()=>grab=null);
   window.addEventListener('pointercancel',()=>grab=null);
   bar.addEventListener('pointermove',e=>{if(!grab)return;if(!(e.buttons&1)){grab=null;return}if(Math.abs(e.screenX-grab.x)+Math.abs(e.screenY-grab.y)<4)return;grab=null;apiBridge().start_window_drag?.()});
   bar.addEventListener('dblclick',e=>{if(!document.body.classList.contains('native-system-drag')&&!e.target.closest(interactive))apiBridge().maximize()});
  }
  const refreshWindow=async()=>{try{const state=await apiBridge().window_state?.();document.body.classList.toggle('native-window-maximized',!!state?.maximized);document.body.classList.toggle('native-system-drag',!isMac&&!!state?.systemDrag)}catch{}};
  window.addEventListener('resize',refreshWindow);refreshWindow();
  if(!isMac){
   for(const edge of ['left','right','top','bottom','top-left','top-right','bottom-left','bottom-right']){
    const handle=document.createElement('div');handle.className='native-resize-edge edge-'+edge;
    handle.setAttribute('aria-hidden','true');handle.onpointerdown=e=>{if(e.button!==0)return;e.preventDefault();e.stopPropagation();grab=null;apiBridge().start_window_resize?.(edge)};document.body.append(handle);
   }
  }
  const version=document.createElement('span');version.className='client-version';version.textContent=document.documentElement.dataset.appVersion||'';brand.append(version);
  const feedback=document.createElement('button');feedback.className='client-feedback-trigger';feedback.textContent='反馈';feedback.setAttribute('aria-label','反馈与建议');bar.querySelector('.head-btns').before(feedback);feedback.onclick=()=>openFeedback(feedback);
  if(!isMac){
   const layout=document.createElement('button');layout.className='client-layout-trigger';layout.textContent='分屏';layout.title='窗口分屏，也可拖动顶栏到屏幕边缘';layout.setAttribute('aria-expanded','false');layout.setAttribute('aria-haspopup','menu');feedback.before(layout);
   const layoutMenu=document.createElement('div');layoutMenu.className='client-layout-menu';layoutMenu.hidden=true;layoutMenu.setAttribute('role','menu');
   const closeLayout=()=>{layoutMenu.hidden=true;layout.setAttribute('aria-expanded','false')};
   for(const [side,label]of [['left','左半屏'],['right','右半屏'],['restore','还原窗口']]){const item=document.createElement('button');item.textContent=label;item.setAttribute('role','menuitem');item.onclick=async()=>{closeLayout();try{await apiBridge().tile_window(side);refreshWindow()}catch(e){note(e.message)}};layoutMenu.append(item)}
   document.body.append(layoutMenu);layout.onclick=()=>{layoutMenu.hidden=!layoutMenu.hidden;layout.setAttribute('aria-expanded',String(!layoutMenu.hidden));if(!layoutMenu.hidden){const rect=layout.getBoundingClientRect();layoutMenu.style.top=rect.bottom+8+'px';layoutMenu.style.left=Math.max(8,Math.min(innerWidth-160,rect.left))+'px';layoutMenu.querySelector('button').focus()}};
   document.addEventListener('pointerdown',e=>{if(!layoutMenu.contains(e.target)&&e.target!==layout)closeLayout()});
   layoutMenu.onkeydown=e=>{const items=[...layoutMenu.querySelectorAll('button')],index=items.indexOf(document.activeElement);if(e.key==='Escape'){closeLayout();layout.focus()}if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();items[(index+(e.key==='ArrowDown'?1:items.length-1))%items.length].focus()}};
   const captions=document.createElement('div');captions.className='native-caption';
   for(const [label,cls,action] of [['最小化','caption-min',()=>apiBridge().minimize()],['最大化或还原','caption-max',()=>apiBridge().maximize()],['关闭客户端','caption-close',requestClose]]){
    const button=document.createElement('button');button.setAttribute('aria-label',label);button.title=label;const icon=document.createElement('span');icon.className=cls;if(cls==='caption-close')icon.textContent='×';button.append(icon);button.onclick=action;captions.append(button);
   }
   bar.append(captions);
  }
  const more=document.getElementById('more'),original=more.onclick;
  more.onclick=e=>{if(e.target.closest('[data-action="exit_app"]')){more.open=false;requestClose();return}original?.(e)};
 }
 const layer=document.createElement('div');layer.className='client-feedback-layer';layer.hidden=true;
 layer.innerHTML='<section class="client-feedback-card" role="dialog" aria-modal="true" aria-labelledby="client-feedback-title"><div class="client-feedback-top"><h2 id="client-feedback-title">反馈与建议</h2><button aria-label="关闭反馈">×</button></div><p>告诉我哪里不好用、希望怎样改。反馈保存在本机；导出后发到本次对话，就能继续迭代。</p><label>反馈类型<select aria-label="反馈类型"><option>界面建议</option><option>功能问题</option><option>启动或性能</option><option>其他</option></select></label><label>具体描述<textarea aria-label="反馈内容" maxlength="5000" placeholder="例如：稿件字体想再大一点；拖动中间分栏时……"></textarea></label><div class="client-feedback-status" role="status"></div><div class="client-feedback-actions"><button data-feedback="export">导出反馈</button><button class="primary" data-feedback="save">保存反馈</button></div></section>';
 document.body.append(layer);
 const text=layer.querySelector('textarea'),status=layer.querySelector('[role=status]'),category=layer.querySelector('select');
 function openFeedback(opener){feedbackOpener=opener;layer.hidden=false;status.textContent='';text.focus()}
 function closeFeedback(){layer.hidden=true;feedbackOpener?.focus()}
 layer.querySelector('[aria-label="关闭反馈"]').onclick=closeFeedback;
 layer.addEventListener('click',e=>{if(e.target===layer)closeFeedback()});
 layer.addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();closeFeedback()}if(e.key==='Tab'){const items=[...layer.querySelectorAll('button,select,textarea')].filter(x=>!x.disabled),first=items[0],last=items.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}}});
 for(const button of layer.querySelectorAll('[data-feedback]'))button.onclick=async()=>{button.disabled=true;try{const result=button.dataset.feedback==='save'?await apiBridge().save_feedback(text.value,category.value):await apiBridge().export_feedback();status.textContent=result.message;if(result.saved&&button.dataset.feedback==='save')text.value=''}catch(error){status.textContent=error.message||'暂未保存，请重试'}finally{button.disabled=false}};
 window.addEventListener('pywebviewready',initialize);
 if(apiBridge())initialize();
})();
