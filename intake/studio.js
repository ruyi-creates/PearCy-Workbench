/* R2V 3.0 — light review workspace. Media bytes, clipboard and annotations stay untouched. */
(()=>{
'use strict';
const ruler=el('div','time-ruler'),cursor=el('div','timeline-cursor'),tip=el('div','seek-tooltip hidden');
ruler.id='time-ruler';cursor.id='timeline-cursor';tip.id='seek-tooltip';timeline.prepend(ruler);lane.append(cursor);document.body.append(tip);
let rulerKey='',clockFrame=0;
function seconds(n){return n<60?n.toFixed(n%1?1:0)+'s':Math.floor(n/60)+':'+String(Math.floor(n%60)).padStart(2,'0')}
function drawTime(){const v=target(),d=Number.isFinite(v?.duration)?v.duration:0,w=rail.clientWidth,key=d+':'+Math.round(w/40);if(key!==rulerKey){rulerKey=key;ruler.replaceChildren();if(d){const desired=d/Math.max(2,Math.floor(w/65));const steps=[.1,.2,.5,1,2,5,10,15,30,60,120,300,600,1800,3600];const step=steps.find(x=>x>=desired)||3600;for(let t=0;t<d;t+=step){const n=el('span','time-tick',seconds(t));n.style.left=(t/d*100)+'%';ruler.append(n)}const end=el('span','time-tick',seconds(d));end.style.left='100%';ruler.append(end)}}if(!cursor.isConnected)lane.append(cursor);cursor.style.left=(d?Math.min(100,(v?.currentTime||0)/d*100):0)+'%';}
const previousClock=updateClock;updateClock=function(){previousClock();drawTime()};
rail.addEventListener('pointermove',e=>{const r=rail.getBoundingClientRect(),v=target();if(!Number.isFinite(v?.duration)||r.width<1)return;const x=Math.max(r.left+7,Math.min(r.right-7,e.clientX));const time=Math.max(0,Math.min(1,(x-r.left-7)/(r.width-14)))*v.duration;tip.textContent=time.toFixed(3)+' 秒';tip.style.left=Math.max(48,Math.min(innerWidth-48,x))+'px';tip.style.top=(r.top-5)+'px';tip.classList.remove('hidden')});
for(const event of ['pointerleave','pointerup','pointercancel'])rail.addEventListener(event,()=>tip.classList.add('hidden'));
new ResizeObserver(drawTime).observe(timeline);
// Keep the clock and playhead smooth without rebuilding task/material/text nodes per frame.
function animate(){clockFrame=0;const v=target();if(v&&!v.paused&&!v.ended){updateClock();clockFrame=requestAnimationFrame(animate)}}
const beforeMedia=makeMedia;makeMedia=function(a,host){beforeMedia(a,host);const v=host.querySelector('video');if(host===$('targetstage')&&v){v.addEventListener('play',()=>{if(!clockFrame)clockFrame=requestAnimationFrame(animate)});v.addEventListener('pause',()=>{cancelAnimationFrame(clockFrame);clockFrame=0;updateClock()});v.addEventListener('loadedmetadata',drawTime)}drawTime()};
// Real video covers, decoded locally by the same browser. Two jobs at most, bounded cache.
const covers=new Map(),jobs=[],queued=new Set();let working=0;
function key(a){return a.fileId+':'+(a.version||'')}
function installCover(a,data){for(const card of $('assets').querySelectorAll('.asset')){if(card.dataset.coverKey!==key(a))continue;const old=card.querySelector('.type,img');if(!old)continue;const im=el('img');im.alt=a.role==='target_video'?'目标视频封面':'参考视频封面';im.src=data;old.replaceWith(im)}}
function nextCover(){while(working<2&&jobs.length){const a=jobs.shift(),k=key(a);working++;const video=document.createElement('video');video.muted=true;video.preload='metadata';video.playsInline=true;let done=false;const timer=setTimeout(()=>finish(null),9000);function finish(data){if(done)return;done=true;clearTimeout(timer);video.pause();video.removeAttribute('src');video.load();if(data){covers.set(k,data);if(covers.size>100)covers.delete(covers.keys().next().value);installCover(a,data)}queued.delete(k);working--;nextCover()}
video.addEventListener('error',()=>finish(null),{once:true});video.addEventListener('loadedmetadata',()=>{if(!video.videoWidth||!Number.isFinite(video.duration)){finish(null);return}video.currentTime=Math.min(.12,video.duration/2)},{once:true});video.addEventListener('seeked',()=>{try{const c=document.createElement('canvas');c.width=160;c.height=90;const ctx=c.getContext('2d');ctx.fillStyle='#c7cdc4';ctx.fillRect(0,0,160,90);const s=Math.min(160/video.videoWidth,90/video.videoHeight),w=video.videoWidth*s,h=video.videoHeight*s;ctx.drawImage(video,(160-w)/2,(90-h)/2,w,h);finish(c.toDataURL('image/jpeg',.72))}catch(_){finish(null)}},{once:true});video.src=mediaURL(a);}}
const beforeShelf=renderShelf;renderShelf=function(){beforeShelf();const assets=task()?.assets||[];[...$('assets').querySelectorAll('.asset')].forEach((card,i)=>{const a=assets[i];if(!a)return;card.dataset.coverKey=key(a);card.setAttribute('aria-pressed',String(a.id===refId&&compare));if(a.ready&&(a.role==='video'||a.role==='target_video')){const cached=covers.get(key(a));if(cached)installCover(a,cached);else if(!queued.has(key(a))){queued.add(key(a));jobs.push(a)}}});nextCover()};
// Menu and feedback polish: dismiss unrelated menus, keep transient button labels stable.
document.addEventListener('click',e=>{document.querySelectorAll('details[open]').forEach(d=>{if(!d.contains(e.target))d.open=false})});
strip.append(exitExpanded);$('add').classList.add('primary');$('start').classList.remove('primary');
shelfTitle.textContent='本题素材';selectAssets.textContent='多选';
const beforeSelect=selectAssets.onclick;selectAssets.onclick=()=>{beforeSelect();selectAssets.textContent=$('assets').classList.contains('selection-mode')?'完成选择':'多选'};
$('compare').title='打开参考素材，与目标视频并排核对；再次点击关闭';
$('fullscreen').title='把当前观察区放大；Esc 返回';
$('edit').title='粘贴或编辑本题核对稿，按题自动保存';
$('copyfiles').title='复制已选实际文件，切到 GPT 聊天输入框直接粘贴';
const beforeSync=syncWorkflow;syncWorkflow=function(){beforeSync();const selectedCount=selected.size,available=task()?.assets.filter(a=>selected.has(a.id)&&a.ready).length||0;selectAssets.textContent=$('assets').classList.contains('selection-mode')?'完成选择':'多选';shelfTitle.textContent=task()?`本题素材 · ${task().total} 份`:'本题素材';if(!workflow.notice.has(current)&&task())transferNote.textContent=selectedCount?`已选 ${selectedCount} 份${available<selectedCount?'，其中 '+(selectedCount-available)+' 份尚不可用':''} · 复制后到聊天框粘贴`:'尚未选择素材 · 点击“多选”后勾选';};
// Keep click targets steady during async copy; polling only updates functional state.
const beforeAct=act;act=async function(button,fn){const width=button.getBoundingClientRect().width;button.style.minWidth=width+'px';await beforeAct(button,fn);button.style.minWidth='';};
// Per-media time positions survive switching tasks/references within this page session.
const positions=new Map();const beforePositionMedia=makeMedia;makeMedia=function(a,host){const old=host.querySelector('video,audio');if(old&&host.dataset.mediaKey&&Number.isFinite(old.currentTime))positions.set(host.dataset.mediaKey,old.currentTime);beforePositionMedia(a,host);host.dataset.mediaKey=a?key(a):'';const v=host.querySelector('video,audio');const at=a?positions.get(key(a)):null;if(v&&Number.isFinite(at))v.addEventListener('loadedmetadata',()=>{v.pause();v.currentTime=Math.min(at,Math.max(0,v.duration-.001))},{once:true});};
// Preserve position when the reference is closed by the existing controller.
const beforeClose=closeReference;closeReference=function(){const v=referenceMedia();if(v&&$('refstage').dataset.mediaKey)positions.set($('refstage').dataset.mediaKey,v.currentTime);beforeClose()};
const beforeRender=render;render=function(){beforeRender();drawTime()};
// Existing initial media was mounted before this module; rebind just once before interaction.
mediaSig='';targetSig='';refSig='';render();renderShelf();syncWorkflow();drawTime();
})();
