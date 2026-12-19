/* Keep all existing task/media/save controllers. Only add layout controls. */
(()=>{
 'use strict';
 const host=document.getElementById('review'),media=host.querySelector('.review-media'),doc=host.querySelector('.review-doc');
 media.id='apple-media';doc.id='apple-manuscript';
 const separator=document.createElement('div');separator.className='apple-splitter';separator.tabIndex=0;
 separator.setAttribute('role','separator');separator.setAttribute('aria-label','调整视频与稿件宽度');separator.setAttribute('aria-orientation','vertical');separator.setAttribute('aria-controls','apple-media apple-manuscript');
 const hint=document.createElement('span');separator.append(hint);media.after(separator);
 let ratio=43,available=0,drag=null,changed=false,saveChain=Promise.resolve();
 function bounds(){return available>=752?[Math.max(10,332/available*100),Math.min(90,(available-420)/available*100)]:[10,90]}
 function paint(){const [lo,hi]=bounds(),live=Math.max(lo,Math.min(hi,ratio));host.style.setProperty('--video-width',live+'fr');host.style.setProperty('--doc-width',(100-live)+'fr');separator.setAttribute('aria-valuemin',String(Math.ceil(lo)));separator.setAttribute('aria-valuemax',String(Math.floor(hi)));separator.setAttribute('aria-valuenow',String(Math.round(live)));separator.setAttribute('aria-valuetext','视频 '+Math.round(live)+'%，稿件 '+Math.round(100-live)+'%');hint.textContent='视频 '+Math.round(live)+'% · 稿件 '+Math.round(100-live)+'% ｜ 双击还原';}
 function measure(){if(host.hidden||innerWidth<900||document.body.classList.contains('apple-document')||document.body.classList.contains('expanded-media'))return;const rect=host.getBoundingClientRect(),rail=host.querySelector('.review-task-rail').getBoundingClientRect();available=Math.max(0,rect.right-parseFloat(getComputedStyle(host).paddingRight)-rail.right-12);paint()}
 function save(){const value=ratio;saveChain=saveChain.catch(()=>{}).then(async()=>{const response=await fetch(location.pathname+'appearance',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ratio:value}),keepalive:true});if(!response.ok)throw Error('宽度未保存');}).catch(()=>{if(typeof note==='function')note('宽度暂未保存，下次调整时重试');});}
 function update(value){const [lo,hi]=bounds();ratio=Math.max(lo,Math.min(hi,value));changed=true;paint()}
 separator.addEventListener('pointerdown',e=>{if(e.button!==0)return;measure();if(!available)return;e.preventDefault();separator.focus();drag={id:e.pointerId,x:e.clientX,ratio:Math.max(bounds()[0],Math.min(bounds()[1],ratio))};separator.setPointerCapture(e.pointerId);document.body.classList.add('apple-dragging');});
 separator.addEventListener('pointermove',e=>{if(drag&&e.pointerId===drag.id)update(drag.ratio+(e.clientX-drag.x)/available*100)});
 function end(e){if(!drag||e.pointerId!==drag.id)return;drag=null;document.body.classList.remove('apple-dragging');if(separator.hasPointerCapture(e.pointerId))separator.releasePointerCapture(e.pointerId);save()}
 for(const event of ['pointerup','pointercancel','lostpointercapture'])separator.addEventListener(event,end);
 separator.addEventListener('dblclick',()=>{ratio=43;changed=true;paint();save()});
 separator.addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight','Home','Enter'].includes(e.key))return;e.preventDefault();measure();if(e.key==='Home'||e.key==='Enter'){ratio=43;changed=true;paint()}else update(Number(separator.getAttribute('aria-valuenow'))+(e.key==='ArrowLeft'?-1:1)*(e.shiftKey?5:2));save()});
 const modes=document.createElement('div');modes.className='apple-modes';modes.setAttribute('role','group');modes.setAttribute('aria-label','工作区布局');
 for(const [label,documentOnly] of [['并排核对',false],['文稿预览',true]]){const button=document.createElement('button');button.textContent=label;button.setAttribute('aria-pressed',String(!documentOnly));button.onclick=()=>{document.body.classList.toggle('apple-document',documentOnly);document.body.classList.remove('expanded-media');document.getElementById('expand').textContent='放大画面';for(const item of modes.children)item.setAttribute('aria-pressed',String(item===button));requestAnimationFrame(measure)};modes.append(button)}
 document.querySelector('.head-btns').before(modes);
 function syncMode(){modes.hidden=!document.body.classList.contains('review-mode');requestAnimationFrame(measure)}
 new MutationObserver(syncMode).observe(document.body,{attributes:true,attributeFilter:['class']});new ResizeObserver(measure).observe(host);window.addEventListener('resize',measure);
 fetch(location.pathname+'appearance').then(r=>{if(!r.ok)throw Error();return r.json()}).then(data=>{if(!changed&&typeof data.ratio==='number'&&Number.isFinite(data.ratio)&&data.ratio>=10&&data.ratio<=90){ratio=data.ratio;paint()}}).catch(()=>{});
 paint();syncMode();
})();


