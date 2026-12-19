/* 原片边界、横竖屏自适应与人工时间记录；不修改媒体或标注正文。 */
const MARK_TYPES={cut:{name:'切镜',color:'#138473',symbol:'◆'},scene:{name:'换场景',color:'#b57a13',symbol:'■'},action:{name:'动作节点',color:'#7852bc',symbol:'▲'},note:{name:'待核',color:'#c04462',symbol:'●'}};
const markCache=new Map(),markPending=new Map(),markQueues=new Map(),markUndo=new Map();let markTask=null,markSignature='',markTimer=null,scrubbing=false;
const viewer=$('targetviewer');
const timeline=el('div','timeline');timeline.id='timeline';
const lane=el('div','marker-lane');lane.id='marker-lane';
const rail=el('input','seek-rail');rail.id='timeline-seek';rail.type='range';rail.min=0;rail.max=0;rail.step=.001;rail.value=0;rail.disabled=true;rail.setAttribute('aria-label','目标视频时间进度条');
timeline.append(lane,rail);
const markbar=el('div','markbar'),type=el('select');type.id='marker-type';type.setAttribute('aria-label','时间标记类型');
for(const [key,v] of Object.entries(MARK_TYPES)){const o=el('option','',v.symbol+' '+v.name);o.value=key;type.append(o)}
const addMark=el('button','','＋ 记录切镜');addMark.id='add-marker';
const undoMark=el('button','quiet','撤销');undoMark.id='undo-marker';
const copyMarks=el('button','quiet','复制时间点');copyMarks.id='copy-markers';
const markStatus=el('span','marker-status','人工记录 · M 键打点');markStatus.id='marker-status';
markbar.append(type,addMark,undoMark,copyMarks,markStatus);
const chips=el('div','marker-chips');chips.id='marker-chips';
const controls=document.querySelector('.transport');
const play=el('button','','▶ 播放');play.id='target-play';
const mute=el('button','','声音 开');mute.id='target-mute';
const volume=el('input');volume.type='range';volume.min=0;volume.max=1;volume.step=.05;volume.value=1;volume.id='target-volume';volume.setAttribute('aria-label','目标视频音量');
controls.prepend(mute,volume);
play.className='primary playback-primary';
controls.append(play);
viewer.append(timeline,controls,markbar,chips);
const frameInfo=el('span','frame-info','原片边界内保留自带黑边');frameInfo.title='细线框内为完整原片，自带黑边、水印等保持原样；框外灰格只是播放器留白。';frameInfo.id='frame-info';viewer.querySelector('.vbar').append(frameInfo);
function fitFrame(host){const media=host.querySelector('video,img'),frame=host.querySelector('.media-fit');if(!media||!frame)return;const w=media.videoWidth||media.naturalWidth,h=media.videoHeight||media.naturalHeight;if(!w||!h)return;const a=host.getBoundingClientRect();const scale=Math.min(Math.max(1,a.width-24)/w,Math.max(1,a.height-24)/h);frame.style.width=Math.floor(w*scale)+'px';frame.style.height=Math.floor(h*scale)+'px';host.parentElement.dataset.orientation=h>w?'portrait':'landscape';if(host===$('targetstage')){frameInfo.textContent=`${w} × ${h} · ${h>w?'竖屏':w===h?'方形':'横屏'} · 框内为原片`;rail.disabled=false;rail.max=Number.isFinite(media.duration)?media.duration:0} }
const frameObserver=new ResizeObserver(entries=>entries.forEach(e=>fitFrame(e.target)));frameObserver.observe($('targetstage'));frameObserver.observe($('refstage'));
const originalMakeMedia=makeMedia;
makeMedia=function(a,host){originalMakeMedia(a,host);const media=host.querySelector('video,img');if(!media)return;const frame=el('div','media-fit');media.replaceWith(frame);frame.append(media);const update=()=>{fitFrame(host);renderMarkers(true)};media.addEventListener('loadedmetadata',update);media.addEventListener('load',update);if(media.tagName==='VIDEO'&&host===$('targetstage')){media.controls=false;media.volume=Number(volume.value);media.muted=mute.dataset.muted==='true';for(const event of ['play','pause','ended','volumechange','loadedmetadata'])media.addEventListener(event,updatePlayer);media.addEventListener('click',togglePlayback);media.style.cursor='pointer';media.title='点击画面播放 / 暂停 · 空格同样可用';trackPresentedFrame(media)}requestAnimationFrame(update)};
function updatePlayer(){const v=target();play.disabled=!v;mute.disabled=!v;volume.disabled=!v;play.textContent=v&&!v.paused?'⏸ 暂停':'▶ 播放';mute.textContent=v&&(v.muted||!v.volume)?'声音 关':'声音 开';if(v){mute.dataset.muted=String(v.muted);volume.value=v.volume}addMark.disabled=!v||!Number.isFinite(v.duration);rail.disabled=addMark.disabled}
const oldClock=updateClock;
updateClock=function(){oldClock();const v=target();if(v&&!scrubbing){rail.max=Number.isFinite(v.duration)?v.duration:0;rail.value=v.currentTime;rail.setAttribute('aria-valuetext',v.currentTime.toFixed(3)+' 秒')}updatePlayer()};
async function togglePlayback(){const v=target();if(!v)return;try{if(v.paused)await v.play();else v.pause()}catch(e){notify('视频暂时无法播放，请检查媒体是否已加载',true)}}
play.onclick=togglePlayback;
mute.onclick=()=>{const v=target();if(v){v.muted=!v.muted;updatePlayer()}};volume.oninput=()=>{const v=target();if(v){v.volume=Number(volume.value);v.muted=false;updatePlayer()}};
function pauseAtRail(){const v=target();if(v){v.pause();v.currentTime=Math.max(0,Math.min(Number(rail.value),v.duration||0));oldClock()}}
rail.onpointerdown=()=>{scrubbing=true;target()?.pause()};rail.oninput=pauseAtRail;rail.onpointerup=()=>{pauseAtRail();scrubbing=false;updateClock()};rail.onpointercancel=()=>{target()?.pause();scrubbing=false};rail.onchange=()=>{pauseAtRail();scrubbing=false;updateClock()};
function marksFor(id=current){return markCache.get(id)||task()?.markers||[]}
function jumpMark(time){const v=target();if(v&&Number.isFinite(v.duration)){v.pause();v.currentTime=Math.max(0,Math.min(time,v.duration));updateClock()}}
function changeMarks(next){if(!current)return;markUndo.set(current,structuredClone(marksFor()));markCache.set(current,next);markPending.set(current,next);markSignature='';renderMarkers();clearTimeout(markTimer);const id=current;markTimer=setTimeout(()=>saveMarkers(id,next),300)}
function recordMarker(capturedTime){const v=target();if(!v||!Number.isFinite(v.duration)){notify('视频加载完成后才能记录时间点',true);return}const time=Math.round((Number.isFinite(capturedTime)?capturedTime:visibleTime(v))*1000)/1000,kind=type.value,list=marksFor();if(list.some(m=>m.kind===kind&&Math.abs(m.time-time)<.015)){notify('这个时间点已记录');return}changeMarks([...list,{id:Date.now().toString(36)+Math.random().toString(36).slice(2,8),time,kind,note:''}].sort((a,b)=>a.time-b.time));notify(`已记录 ${MARK_TYPES[kind].name} ${time.toFixed(3)} 秒`)}
let pressedMarkTime=null;addMark.onpointerdown=e=>{const v=target();pressedMarkTime=v?visibleTime(v,e.timeStamp):null};addMark.onclick=()=>{recordMarker(pressedMarkTime);pressedMarkTime=null};addMark.onpointercancel=()=>pressedMarkTime=null;type.onchange=()=>addMark.textContent='＋ 记录'+MARK_TYPES[type.value].name;
undoMark.onclick=()=>{const prev=markUndo.get(current);if(prev)changeMarks(structuredClone(prev))};
copyMarks.onclick=async()=>{if(!current)return;const text=marksFor().map(m=>`第${m.time.toFixed(3)}秒｜${MARK_TYPES[m.kind].name}${m.note?'｜'+m.note:''}`).join('\n');try{await apiAction('copy_text',{task:current,text});notify('人工记录时间点已复制，保留小数秒')}catch(e){notify(e.message,true)}};
function renderMarkers(force=false){const v=target(),duration=v&&Number.isFinite(v.duration)?v.duration:0,list=marksFor(),sig=JSON.stringify([current,duration,list]);if(sig===markSignature&&!force)return;markSignature=sig;lane.replaceChildren();chips.replaceChildren();for(const [i,m] of list.entries()){const meta=MARK_TYPES[m.kind]||MARK_TYPES.note;const label=`${meta.name} ${m.time.toFixed(3)} 秒${m.note?' · '+m.note:''}`;const pin=el('button','marker-pin',meta.symbol);pin.style.left=(duration?Math.min(100,m.time/duration*100):0)+'%';pin.style.top=(i%2?13:0)+'px';pin.style.color=m.color||meta.color;pin.title=label;pin.setAttribute('aria-label',label);pin.onclick=()=>jumpMark(m.time);pin.oncontextmenu=e=>markerMenu(e,m);lane.append(pin);const chip=el('button','marker-chip',`${meta.symbol} ${m.time.toFixed(3)} ${meta.name}`);chip.style.setProperty('--marker-color',m.color||meta.color);chip.title=label;chip.onclick=()=>jumpMark(m.time);chip.oncontextmenu=e=>markerMenu(e,m);chips.append(chip)}undoMark.disabled=!markUndo.has(current);copyMarks.disabled=!list.length;markStatus.textContent=markPending.has(current)?'保存中…':list.length?`${list.length} 个时间点 · M / F8打点 · ← →精调`:'点击画面暂停 · 空格播放 · M / F8打点';updatePlayer()}
function markerMenu(e,m){e.preventDefault();document.querySelectorAll('.marker-menu').forEach(n=>n.remove());const menu=el('div','menu marker-menu');menu.style.position='fixed';menu.style.zIndex=40;menu.style.left=Math.min(e.clientX,innerWidth-205)+'px';menu.style.top=Math.max(6,Math.min(e.clientY,innerHeight-325))+'px';const run=(label,fn)=>{const b=el('button','',label);b.onclick=()=>{menu.remove();fn()};menu.append(b)};const colors=el('div','marker-colors');colors.style.cssText='display:flex;gap:3px;padding:6px';for(const [name,color] of [['青绿','#138473'],['橙黄','#b57a13'],['紫色','#7852bc'],['玫红','#c04462'],['蓝色','#2873bc'],['灰色','#7b8493']]){const b=el('button','','●');b.style.cssText='padding:2px 5px;min-height:28px;width:auto;color:'+color;b.title='只改颜色：'+name;b.setAttribute('aria-label','只改标记颜色为'+name);b.onclick=()=>{menu.remove();changeMarks(marksFor().map(x=>x.id===m.id?{...x,color}:x))};colors.append(b)}menu.append(colors);for(const [key,meta] of Object.entries(MARK_TYPES))run(meta.symbol+' 改为'+meta.name,()=>changeMarks(marksFor().map(x=>x.id===m.id?{...x,kind:key}:x)));run('修改时间',()=>{const t=prompt('输入精确秒数（保留原始小数时间）',m.time.toFixed(3));if(t===null)return;const time=Number(t),v=target();if(!t.trim()||!Number.isFinite(time)||time<0||time>(v?.duration||0)){notify('时间应在视频范围内',true);return}changeMarks(marksFor().map(x=>x.id===m.id?{...x,time:Math.round(time*1000)/1000}:x).sort((a,b)=>a.time-b.time))});run('备注',()=>{const note=prompt('时间点备注',m.note||'');if(note!==null)changeMarks(marksFor().map(x=>x.id===m.id?{...x,note:note.slice(0,200)}:x))});run('删除此标记',()=>changeMarks(marksFor().filter(x=>x.id!==m.id)));document.body.append(menu);setTimeout(()=>document.addEventListener('click',()=>menu.remove(),{once:true}),0)}
async function saveMarkers(id,list){try{const previous=markQueues.get(id)||Promise.resolve();const saving=previous.catch(()=>{}).then(()=>apiAction('save_markers',{task:id,markers:list}));markQueues.set(id,saving);await saving;if(markQueues.get(id)===saving)markQueues.delete(id);if(JSON.stringify(markPending.get(id))===JSON.stringify(list))markPending.delete(id);if(current===id)renderMarkers(true)}catch(e){markStatus.textContent='标记尚未保存';notify(e.message,true)}}
const oldFlush=flushDraft;flushDraft=async function(){await oldFlush();clearTimeout(markTimer);await Promise.all([...markPending].map(([id,list])=>saveMarkers(id,list)))};
const originalRender=render;render=function(){originalRender();if(markTask!==current){markTask=current;markSignature='';if(!markCache.has(current)&&task())markCache.set(current,structuredClone(task().markers||[]))}renderMarkers();requestAnimationFrame(()=>{fitFrame($('targetstage'));fitFrame($('refstage'))})};
// Capture at keydown, including when the scrubber, speed selector or buttons retain focus.
// Text editing and Chinese input composition keep normal typing behavior.
function textEditing(node){return !!node?.closest('textarea,input:not([type=range]):not([type=button]):not([type=checkbox]),[contenteditable]:not([contenteditable=false])')}
document.addEventListener('keydown',e=>{
 if(e.key==='Escape')document.querySelectorAll('.marker-menu').forEach(n=>n.remove());
 if(e.ctrlKey||e.metaKey||e.altKey||e.isComposing||textEditing(e.target)||e.target.closest('.warm-scroll')||document.querySelector('.modal:not(.hidden)'))return;
 const markKey=e.code==='F8'||e.key==='F8'||((e.code==='KeyM'||e.key.toLowerCase()==='m')&&!textEditing(e.target));
 if(markKey){e.preventDefault();e.stopImmediatePropagation();if(!e.repeat){const v=target();recordMarker(v?visibleTime(v,e.timeStamp):undefined)}return}
 if(textEditing(e.target))return;
 if(e.code==='Space'||e.key===' '){e.preventDefault();e.stopImmediatePropagation();if(!e.repeat)togglePlayback();return}
 if(e.key==='ArrowLeft'||e.key==='ArrowRight'){if(e.target.closest('#target-volume,#resize,#reference-seek'))return;e.preventDefault();e.stopImmediatePropagation();nudge((e.key==='ArrowLeft'?-1:1)*(e.shiftKey?.5:.04))}
},true);
const presentedFrames=new WeakMap();
function trackPresentedFrame(v){v.addEventListener('seeking',()=>presentedFrames.set(v,[]));if(!v.requestVideoFrameCallback)return;const cb=(_,meta)=>{const frames=presentedFrames.get(v)||[];frames.push({time:meta.mediaTime,shown:meta.expectedDisplayTime});if(frames.length>120)frames.shift();presentedFrames.set(v,frames);if(v.isConnected)v.requestVideoFrameCallback(cb)};v.requestVideoFrameCallback(cb)}
function visibleTime(v,stamp=performance.now()){const frames=presentedFrames.get(v)||[];let at=stamp>1e12?stamp-performance.timeOrigin:stamp;if(!Number.isFinite(at)||Math.abs(performance.now()-at)>1000)at=performance.now();const shown=frames.filter(f=>f.shown<=at+1).at(-1);return !v.paused&&!v.seeking&&shown&&Math.abs(v.currentTime-shown.time)<.5?shown.time:v.currentTime}
function nudge(delta){const v=target();if(!v||!Number.isFinite(v.duration))return;v.pause();v.currentTime=Math.max(0,Math.min(v.duration,v.currentTime+delta));updateClock()}
const fine=el('div','fine-seek');
const fineTitle=el('span','','精调当前附近 ±1秒');
const fineRail=el('input');fineRail.type='range';fineRail.min=0;fineRail.max=0;fineRail.step=.001;fineRail.disabled=true;fineRail.id='fine-seek';fineRail.setAttribute('aria-label','当前附近两秒精细定位');
const fineTime=el('span','fine-time','0.000秒');
const less=el('button','','−0.04秒'),more=el('button','','＋0.04秒');less.onclick=()=>nudge(-.04);more.onclick=()=>nudge(.04);
fine.append(fineTitle,fineRail,fineTime,less,more);timeline.after(fine);
let fineDragging=false;
function refreshFine(){const v=target();fineRail.disabled=!v||!Number.isFinite(v.duration);less.disabled=more.disabled=fineRail.disabled;if(!v||fineRail.disabled)return;if(!fineDragging){fineRail.min=Math.max(0,v.currentTime-1);fineRail.max=Math.min(v.duration,v.currentTime+1);fineRail.value=v.currentTime}fineTime.textContent=v.currentTime.toFixed(3)+'秒'}
fineRail.onpointerdown=()=>{fineDragging=true;target()?.pause()};
fineRail.oninput=()=>{const v=target();if(v){v.pause();v.currentTime=Number(fineRail.value);fineTime.textContent=v.currentTime.toFixed(3)+'秒';oldClock()}};
function endScrub(){if(scrubbing)target()?.pause();scrubbing=false;if(fineDragging){fineDragging=false;refreshFine()}}
window.addEventListener('pointerup',endScrub);window.addEventListener('pointercancel',endScrub);window.addEventListener('blur',endScrub);fineRail.onchange=endScrub;
const previousClock=updateClock;updateClock=function(){previousClock();refreshFine()};
const primaryPlayback=el('div','primary-playback');primaryPlayback.append(play,addMark);markbar.append(primaryPlayback); // Keep right-hand controls on one row.
markStatus.textContent='点击画面暂停 · 空格播放 · M / F8打点 · ← →精调';
window.addEventListener('beforeunload',e=>{if(markPending.size){e.preventDefault();e.returnValue=''}});renderMarkers();

mediaSig='';targetSig='';refSig='';render();
