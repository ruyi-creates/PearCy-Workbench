/* v2.6 workflow: preserve media, native clipboard and per-task state; improve the path between them. */
const workflow = {search:'',filterSig:'',textNavSig:'',taskId:null,notice:new Map(),intakeIds:[],previewTimer:null,queuedDownload:false};
// Task identity stays visible and has a discoverable edit entry.
const titleNode=$('tasktitle'),panelHeader=titleNode.parentElement,titleBlock=el('div','titleblock');
titleNode.replaceWith(titleBlock);titleBlock.append(titleNode);
const taskStatus=el('div','task-substatus');taskStatus.id='task-substatus';titleBlock.append(taskStatus);
const identityButton=el('button','quiet','改行号');identityButton.id='edit-identity';identityButton.title='分别修改原表行号与文字备注';
panelHeader.querySelector('.actions').prepend(identityButton);
const nextTask=el('button','next-button','下一题 →');nextTask.id='next-task';nextTask.onclick=()=>{const index=state.tasks.findIndex(t=>t.id===current);if(index>=0&&index<state.tasks.length-1)chooseTask(state.tasks[index+1].id)};
document.querySelector('.textfoot').append(nextTask);
const search=el('input','task-search');search.type='search';search.placeholder='查找行号 / 样本 / 备注';search.setAttribute('aria-label','查找任务');$('tasks').before(search);search.oninput=()=>{workflow.search=search.value.trim().toLowerCase();filterTasks()};
function filterTasks(){for(const [i,node] of [...$('tasks').children].entries()){const item=state.tasks[i];if(item)node.classList.toggle('hidden',!`${item.row||''} ${item.sample} ${item.display||''}`.toLowerCase().includes(workflow.search))}}
document.querySelector('.sidefoot').textContent='选题即切换素材与稿件。行号可更正，下载与核对记录按题保留。';
// Material selection and transfer are adjacent. Original source text is not a compulsory input.
const shelfHead=el('div','shelfhead'),shelfTitle=el('span','','本题素材 · 点击查看，右键复制 / 定位文件');shelfHead.append(shelfTitle,$('all'));$('assets').before(shelfHead);
const transfer=document.querySelector('.transfer');transfer.prepend($('start'));$('start').className='';
$('copyfiles').title='复制所选实际素材文件；粘贴到聊天后，再复制机标';
const transferNote=el('span','hint');transferNote.id='transfer-note';transfer.append(transferNote,$('copyfiles'));$('selection').classList.add('hidden');
// Put precision controls behind a single discoverable toggle, while large playback / record stay on the right.
const strip=el('div','player-strip');strip.id='player-strip';timeline.after(strip);
strip.append($('clock'));
const fineToggle=el('button','','精调');fineToggle.id='toggle-fine';fineToggle.setAttribute('aria-expanded','false');
fine.classList.add('hidden');function setFine(open){fine.classList.toggle('hidden',!open);fineToggle.setAttribute('aria-expanded',String(open));fineToggle.classList.toggle('selected',open);if(open)refreshFine()}
fineToggle.onclick=()=>setFine(fine.classList.contains('hidden'));strip.append(fineToggle);
const tools=el('details','player-tools'),toolsSummary=el('summary','','声音 / 定位');tools.append(toolsSummary,controls);strip.append(tools);
strip.append(type,primaryPlayback);markbar.replaceChildren(markStatus,undoMark,copyMarks);strip.after(fine,markbar,chips);
$('back').textContent='−0.5秒';$('forward').textContent='＋0.5秒';$('seektime').step='.001';
const oldNudge=nudge;nudge=function(delta){setFine(true);oldNudge(delta)};
// Keyboard processing must leave every text-entry modal alone.
const previousTextEditing=textEditing;textEditing=node=>previousTextEditing(node)||!!node?.closest('.modal:not(.hidden)');
// Field navigation is generated from the exact visible document and never rewrites the copied text.
const fieldNav=el('div','fieldnav'),navLabel=el('label','','定位字段'),fieldSelect=el('select');fieldSelect.id='field-jump';fieldSelect.setAttribute('aria-label','跳转机标或核对稿字段');navLabel.htmlFor='field-jump';fieldNav.append(navLabel,fieldSelect);document.querySelector('.textbody').before(fieldNav);
function syncFieldNav(){const heads=[...$('textbody').querySelectorAll('.heading')],sig=JSON.stringify([current,mode,editing,heads.map(h=>h.textContent)]);if(sig===workflow.textNavSig)return;workflow.textNavSig=sig;fieldSelect.replaceChildren();const first=el('option','',editing?'编辑中 · 完成后可按字段跳转':heads.length?'选择字段，直接跳转':'暂无字段');first.value='';fieldSelect.append(first);heads.forEach((node,i)=>{const o=el('option','',node.textContent.replace(/^#+\s*/,''));o.value=String(i);fieldSelect.append(o)});fieldSelect.disabled=editing||!heads.length}
fieldSelect.onchange=()=>{if(fieldSelect.value==='')return;const node=$('textbody').querySelectorAll('.heading')[Number(fieldSelect.value)];if(node)$('textbody').scrollTop=node.offsetTop-$('textbody').offsetTop-12};
const originalTextRender=renderText;renderText=function(){originalTextRender();syncFieldNav()};
// Edit row and free-text label separately; changing either never changes stable task identity.
const rowModal=el('div','modal hidden');rowModal.id='identity-modal';rowModal.setAttribute('role','dialog');rowModal.setAttribute('aria-modal','true');
const rowDialog=el('section','dialog row-dialog'),rowHeading=el('h2','','修改本题编号'),rowHint=el('p','','原表行号和文字备注分开保存。修改后仍对应本题素材和核对稿。');
const rowInput=el('input'),noteInput=el('input');rowInput.id='identity-row';rowInput.inputMode='numeric';rowInput.placeholder='例如 24';noteInput.id='identity-note';noteInput.maxLength=100;noteInput.placeholder='例如 A组 / 返修 / 周一回扫';
for(const [label,input] of [['原表行号',rowInput],['文字备注（可选）',noteInput]]){const l=el('label','',label);l.htmlFor=input.id;rowDialog.append(l,input)}
rowDialog.prepend(rowHeading,rowHint);const rowError=el('div','inline-error'),rowFooter=el('footer'),rowCancel=el('button','','取消'),rowSave=el('button','primary','保存编号');rowFooter.append(rowCancel,rowSave);rowDialog.append(rowError,rowFooter);rowModal.append(rowDialog);document.body.append(rowModal);let editingIdentity=null;
identityButton.onclick=()=>{const t=task();if(!t)return;editingIdentity=t.id;rowInput.value=t.row||'';noteInput.value=t.display||'';rowError.textContent='';rowModal.classList.remove('hidden');rowInput.focus()};rowCancel.onclick=()=>{rowModal.classList.add('hidden');identityButton.focus()};
rowSave.onclick=async()=>{if(rowSave.disabled)return;rowError.textContent='';rowSave.disabled=true;try{await apiAction('set_identity',{task:editingIdentity,row:rowInput.value,display:noteInput.value});rowModal.classList.add('hidden');taskSig='';await reloadSnapshot();notify('行号与备注已保存，仍对应原任务')}catch(e){rowError.textContent=e.message}finally{rowSave.disabled=false}};
rowDialog.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();rowSave.click()}};
// Intake: preview candidate IDs, edit row mapping in place, keep input on every failure.
const intakeDialog=$('intake').querySelector('.dialog'),paste=$('paste'),rows=$('rows'),intakeFooter=intakeDialog.querySelector('footer');
const intakeGrid=el('div','intake-grid'),pasteCol=el('div'),mapCol=el('div'),pasteLabel=el('label','','① 粘贴原表任务'),rowLabel=el('label','','② 按粘贴顺序填写行号');pasteLabel.htmlFor='paste';rowLabel.htmlFor='rows';
pasteCol.append(pasteLabel,paste);mapCol.append(rowLabel,rows);intakeGrid.append(pasteCol,mapCol);intakeFooter.before(intakeGrid);
const mapping=el('div','intake-preview');mapping.id='intake-preview';mapCol.append(mapping);
const importError=el('div','inline-error');importError.id='intake-error';mapCol.append(importError);
const downloadLabel=el('label','import-option'),autoDownload=el('input');autoDownload.type='checkbox';autoDownload.checked=true;autoDownload.id='auto-download';downloadLabel.append(autoDownload,document.createTextNode('加入后立即抓取，也可只加入列表'));mapCol.append(downloadLabel);
const cancelGroup=intakeFooter.querySelector('.actions');intakeFooter.prepend($('clear'));cancelGroup.append($('cancel'),$('ingest'));
function syncIntakeButton(){$('ingest').textContent=autoDownload.checked?'加入并抓取':'加入列表'}autoDownload.onchange=syncIntakeButton;syncIntakeButton();
function discoverIds(text){const out=[],seen=new Set();for(const m of text.matchAll(/([a-zA-Z0-9][a-zA-Z0-9_-]*?)_target_video_\d+\.[a-zA-Z0-9]+/g)){if(!seen.has(m[1])){seen.add(m[1]);out.push(m[1])}}return out}
function expandedRows(value){const result=[];for(const part of value.split(/[,，、;；\s]+/).filter(Boolean)){const range=part.match(/^(\d+)\s*[-–]\s*(\d+)$/);if(range){const a=+range[1],b=+range[2];if(b>=a&&b-a<2000){for(let n=a;n<=b;n++)result.push(String(n))}else result.push(part)}else result.push(part)}return result}
function previewIntake(){const ids=discoverIds(paste.value),values=expandedRows(rows.value);workflow.intakeIds=ids;mapping.replaceChildren();if(!ids.length){mapping.append(el('span','',paste.value.trim()?'暂未找到目标视频文件名；仍可提交，由原表解析器确认。':'粘贴后在这里显示题目与行号的对应关系。'));return}mapping.append(el('div','',`找到 ${ids.length} 个候选样本 · 最终以原表解析为准`));ids.forEach((id,i)=>{const line=el('div','mapping-row'),name=el('span','',id),input=el('input');input.value=values[i]||'';input.inputMode='numeric';input.placeholder='行号';input.setAttribute('aria-label',id+' 对应行号');input.oninput=()=>{const list=[...mapping.querySelectorAll('input')].map(n=>n.value.trim());rows.value=list.join(',')};line.append(name,input);mapping.append(line)});if(values.length&&values.length!==ids.length)mapping.append(el('div','inline-error',`候选 ${ids.length} 题，当前填了 ${values.length} 个行号，请核对。`))}
paste.addEventListener('input',()=>{clearTimeout(workflow.previewTimer);workflow.previewTimer=setTimeout(previewIntake,180)});rows.addEventListener('input',previewIntake);
const oldOpenIntake=$('add').onclick;$('add').onclick=()=>{oldOpenIntake();importError.textContent='';previewIntake()};$('clear').onclick=()=>{paste.value='';rows.value='';importError.textContent='';previewIntake();paste.focus()};
$('ingest').onclick=async()=>{const b=$('ingest');if(b.disabled)return;if(!paste.value.trim()){importError.textContent='请先粘贴原表任务。';paste.focus();return}importError.textContent='';b.disabled=true;$('clear').disabled=true;$('cancel').disabled=true;b.textContent='正在识别…';const submitted=paste.value,submittedRows=rows.value,download=autoDownload.checked;try{await apiAction('ingest',{text:submitted,rows:submittedRows});await reloadSnapshot();if(paste.value===submitted&&rows.value===submittedRows){paste.value='';rows.value=''}previewIntake();paste.focus();if(download&&!state.busy){try{await requestDownload('start');notify('任务已加入，正在抓取；可以继续录入下一批')}catch(e){notify('任务已加入，抓取未启动：'+e.message,true)}}else {if(download&&state.busy)workflow.queuedDownload=true;notify(download&&state.busy?'任务已加入，当前抓取结束后将继续抓取缺失素材':'任务已加入列表')}}catch(e){importError.textContent=e.message+'\n粘贴内容与行号已保留，可修改后重试。'}finally{b.disabled=false;$('clear').disabled=false;$('cancel').disabled=false;syncIntakeButton()}};
async function reloadSnapshot(){const r=await fetch(BASE+'state');if(!r.ok)throw Error('工具连接已断开');const snapshot=await r.json();state=snapshot;lastRevision=snapshot.revision;if(!current||!snapshot.tasks.some(t=>t.id===current))current=snapshot.selected||snapshot.tasks[0]?.id||null;render()}
// Avoid forcing a copy order that would overwrite the file clipboard before pasting it.
$('copyfiles').onclick=()=>act($('copyfiles'),async()=>{const id=current;await apiAction('copy_files',{task:id,assets:[...selected]});workflow.notice.set(id,'素材文件已复制 → 先到 GPT 粘贴，再回来复制机标。');syncWorkflow();notify('素材已复制，请先粘贴到聊天框')});
$('copytext').onclick=()=>act($('copytext'),async()=>{const t=task();if(!t)return;const id=current,text=mode==='machine'?t.machine:mode==='existing'?t.existing_caption:(draftCache.get(id)??t.draft??'');if(!text){notify('当前没有可复制的文字',true);return}await apiAction('copy_text',{task:id,text});workflow.notice.set(id,mode==='machine'?'机标已复制 → 粘贴到聊天框；拿到产出后放入右侧核对稿。':'核对稿已复制 → 可粘贴到标注系统。');syncWorkflow();notify(mode==='machine'?'机标原文已复制':'核对稿原文已复制')});
const baseTransfer=updateTransfer;updateTransfer=function(){baseTransfer();syncWorkflow()};
function syncWorkflow(){if(workflow.queuedDownload&&!state.busy&&!state.parsing){workflow.queuedDownload=false;if(state.tasks.some(x=>x.ready<x.total))requestDownload('start').catch(e=>notify('排队抓取未启动：'+e.message,true))}const t=task();if(!t&&!$('targetstage').querySelector('.onboarding')){const empty=el('div','empty onboarding'),heading=el('strong','','从今天的第一批任务开始'),hint=el('div','','整行粘贴任务，按顺序填写行号。素材和机标会一起留在本题。'),button=el('button','primary','粘贴第一批任务');button.onclick=()=>$('add').click();empty.append(heading,hint,button);$('targetstage').replaceChildren(empty)}identityButton.disabled=!t;const index=state.tasks.findIndex(x=>x.id===current);nextTask.disabled=index<0||index>=state.tasks.length-1;const missing=t?.assets.filter(a=>!a.ready)||[];taskStatus.textContent=t?(state.busy&&missing.length?`抓取中 · 已下载 ${t.ready}/${t.total} 份`:missing.length?`尚缺 ${missing.length} 份：${missing.map(a=>a.label+(a.status_code==='failed'?'（失败）':'')).join('、')}`:`素材齐全 · ${t.total} 份可查看`):'粘贴原表任务，建立本题素材与文字对应';
 transferNote.textContent=workflow.notice.get(current)||(missing.length?'缺失素材下载完成后才可复制整组。可先查看已下载内容。':t?'勾选本题素材，复制后直接到聊天框粘贴。':'加入任务后，素材将在这里按题排列。');
 $('start').disabled=!!state.parsing||(!state.busy&&(!state.tasks.length||state.tasks.every(x=>x.ready===x.total)));$('start').textContent=state.busy?'停止抓取':state.tasks.length&&state.tasks.every(x=>x.ready===x.total)?'下载完成':'抓取缺失';
 const phase=!t||missing.length?'intake':mode==='draft'?'review':'copy';for(const name of ['intake','copy','review'])$('flow-'+name)?.classList.toggle('active',phase===name);syncFieldNav();filterTasks();
}
const oldWorkflowRender=render;render=function(){oldWorkflowRender();syncWorkflow()};
// Shift-click selects a range; right-click operations continue to operate on actual files.
let shelfAnchor=null;const originalShelf=renderShelf;renderShelf=function(){originalShelf();[...$('assets').children].forEach((card,i)=>{const original=card.onclick;card.onclick=e=>{if(e.shiftKey&&shelfAnchor!==null){const list=task()?.assets||[];for(let n=Math.min(shelfAnchor,i);n<=Math.max(shelfAnchor,i);n++)if(list[n])selected.add(list[n].id);renderShelf();return}if(e.ctrlKey||e.metaKey){const a=task()?.assets[i];if(a){selected.has(a.id)?selected.delete(a.id):selected.add(a.id);renderShelf()}return}shelfAnchor=i;original(e)};card.ondblclick=()=>{const a=task()?.assets[i];if(a?.role==='image'&&a.ready)openImage(a)}})};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!rowModal.classList.contains('hidden')){e.preventDefault();rowCancel.click()}});
renderShelf();syncWorkflow();previewIntake();
// During review, give the image more room; material thumbnails remain one click away.
const shelfToggle=el('button','quiet','收起素材');shelfToggle.id='toggle-shelf';shelfHead.append(shelfToggle);let shelfExplicit=null,lastWorkflowMode=mode;
function setShelf(open,manual=false){$('assets').classList.toggle('hidden',!open);shelfToggle.textContent=open?'收起素材':'展开素材';shelfToggle.setAttribute('aria-expanded',String(open));if(manual)shelfExplicit=open;requestAnimationFrame(()=>{fitFrame($('targetstage'));fitFrame($('refstage'))})}
shelfToggle.onclick=()=>setShelf($('assets').classList.contains('hidden'),true);
const beforeShelfRender=render;render=function(){beforeShelfRender();if(workflow.taskId!==current){workflow.taskId=current;shelfExplicit=null;lastWorkflowMode=mode;setShelf(false)}else if(lastWorkflowMode!==mode){lastWorkflowMode=mode;if(shelfExplicit===null)setShelf(false)}};
setShelf(true);
const beforeWorkflowText=renderText;renderText=function(){beforeWorkflowText();if(lastWorkflowMode!==mode){lastWorkflowMode=mode;if(shelfExplicit===null)setShelf(false)}syncWorkflow()};
// Rubber-band selection starts on the empty area of the material shelf, never over a checkbox or video.
let rubber=null;
$('assets').addEventListener('pointerdown',e=>{if(e.button!==0||e.target.closest('.asset'))return;const box=$('assets').getBoundingClientRect();rubber={pointer:e.pointerId,x:e.clientX,y:e.clientY,base:e.ctrlKey||e.metaKey?new Set(selected):new Set(),moved:false,box};$('assets').setPointerCapture(e.pointerId);e.preventDefault()});
$('assets').addEventListener('pointermove',e=>{if(!rubber||rubber.pointer!==e.pointerId)return;const l=Math.min(e.clientX,rubber.x),r=Math.max(e.clientX,rubber.x),t=Math.min(e.clientY,rubber.y),b=Math.max(e.clientY,rubber.y);if(Math.abs(e.clientX-rubber.x)+Math.abs(e.clientY-rubber.y)<5)return;rubber.moved=true;selected=new Set(rubber.base);for(const [i,card] of [...$('assets').querySelectorAll('.asset')].entries()){const rect=card.getBoundingClientRect(),a=task()?.assets[i];if(a&&rect.left<r&&rect.right>l&&rect.top<b&&rect.bottom>t)selected.add(a.id);const checkbox=card.querySelector('input');if(checkbox&&a)checkbox.checked=selected.has(a.id);card.classList.toggle('range-selected',!!a&&selected.has(a.id))}updateTransfer()});
function stopRubber(){if(!rubber)return;rubber=null;renderShelf()}
$('assets').addEventListener('pointerup',stopRubber);$('assets').addEventListener('pointercancel',stopRubber);

const oldStartFlow=$('start').onclick;$('start').onclick=()=>{if(state.busy)workflow.queuedDownload=false;oldStartFlow()};

// v2.7: two media canvases share a row; one target-control deck stays below both.
const sharedDeck=el('div','control-deck');sharedDeck.id='control-deck';
sharedDeck.append(timeline,strip,fine,markbar,chips);$('viewergrid').after(sharedDeck);
const refTools=el('div','reference-transport hidden'),refPlay=el('button','','播放参考'),refSeek=el('input'),refClock=el('span','','0.000秒');
refTools.id='reference-transport';refSeek.type='range';refSeek.min=0;refSeek.max=0;refSeek.step='.001';refSeek.id='reference-seek';refSeek.setAttribute('aria-label','参考素材进度条');
refTools.append(el('span','','参考'),refPlay,refSeek,refClock);sharedDeck.prepend(refTools);
const referenceMedia=()=>$('refstage').querySelector('video,audio');let refScrubbing=false;
function updateReferencePlayer(){const v=referenceMedia();refTools.classList.toggle('hidden',!compare||!v||document.fullscreenElement===$('targetviewer'));if(!v)return;const valid=Number.isFinite(v.duration);refPlay.disabled=!valid;refSeek.disabled=!valid;refSeek.max=valid?v.duration:0;if(!refScrubbing)refSeek.value=v.currentTime;refClock.textContent=v.currentTime.toFixed(3)+' / '+(valid?v.duration.toFixed(3):'0.000')+'秒';refPlay.textContent=v.paused?'播放参考':'暂停参考'}
refPlay.onclick=async()=>{const v=referenceMedia();if(!v)return;try{if(v.paused)await v.play();else v.pause()}catch(e){notify('参考素材暂时无法播放，可右键选择系统打开',true)}};
function pauseReferenceAtRail(){const v=referenceMedia();if(v){v.pause();v.currentTime=Math.max(0,Math.min(Number(refSeek.value),v.duration||0));updateReferencePlayer()}}
refSeek.onpointerdown=()=>{refScrubbing=true;referenceMedia()?.pause()};refSeek.oninput=pauseReferenceAtRail;refSeek.onchange=()=>{pauseReferenceAtRail();refScrubbing=false;updateReferencePlayer()};
refSeek.onpointerup=()=>{pauseReferenceAtRail();refScrubbing=false;updateReferencePlayer()};refSeek.onpointercancel=()=>{referenceMedia()?.pause();refScrubbing=false};
window.addEventListener('pointerup',()=>{if(refScrubbing){referenceMedia()?.pause();refScrubbing=false;updateReferencePlayer()}});window.addEventListener('blur',()=>{if(refScrubbing){referenceMedia()?.pause();refScrubbing=false}});
const beforeReferenceMedia=makeMedia;makeMedia=function(a,host){beforeReferenceMedia(a,host);if(host!==$('refstage'))return;const v=referenceMedia();if(v){v.controls=false;for(const evt of ['loadedmetadata','durationchange','timeupdate','play','pause','ended'])v.addEventListener(evt,updateReferencePlayer);if(v.tagName==='VIDEO'){v.style.cursor='pointer';v.title='点击参考画面播放 / 暂停';v.addEventListener('click',()=>refPlay.click())}else{const caption=el('div','empty','参考音频 · 使用下方参考进度条试听');host.append(caption)}}updateReferencePlayer()};
const refNav=el('div','ref-nav'),prevReference=el('button','','‹'),nextReference=el('button','','›'),closeReferenceButton=el('button','','×');
prevReference.setAttribute('aria-label','上一份参考');nextReference.setAttribute('aria-label','下一份参考');closeReferenceButton.setAttribute('aria-label','关闭参考');
prevReference.title='上一份参考';nextReference.title='下一份参考';closeReferenceButton.title='关闭参考';closeReferenceButton.id='close-reference';
$('refexpand').classList.add('hidden');refNav.append(prevReference,nextReference,closeReferenceButton);$('refviewer').querySelector('.vbar').append(refNav);
function referenceAssets(){return task()?.assets.filter(a=>a.role!=='target_video')||[]}
function closeReference(){compare=false;showReference();renderShelf()}
function selectReference(id){if(compare&&refId===id){closeReference();return}refId=id;compare=true;showReference();renderShelf();setShelf(false,true)}
prevReference.onclick=()=>cycleReference(-1);nextReference.onclick=()=>cycleReference(1);
function cycleReference(direction){const list=referenceAssets(),i=list.findIndex(a=>a.id===refId);if(list.length){refId=list[(Math.max(0,i)+direction+list.length)%list.length].id;compare=true;showReference();renderShelf()}}
closeReferenceButton.onclick=closeReference;
showReference=function(){const list=referenceAssets();if(compare&&!list.length)compare=false;document.body.classList.toggle('compare-open',compare);$('viewergrid').classList.toggle('compare',compare);$('refviewer').classList.toggle('hidden',!compare);$('compare').textContent=compare?'关闭参考':'打开参考';$('compare').setAttribute('aria-expanded',String(compare));if(!compare){$('refstage').querySelectorAll('video,audio').forEach(v=>{v.pause();v.removeAttribute('src');v.load()});$('refstage').replaceChildren();refSig='';refTools.classList.add('hidden')}else{const a=list.find(a=>a.id===refId)||list[0];refId=a.id;const index=list.indexOf(a);$('reflabel').textContent=a.label+' · '+(index+1)+'/'+list.length;const rs=JSON.stringify([current,a]);if(rs!==refSig){refSig=rs;makeMedia(a,$('refstage'))}prevReference.disabled=nextReference.disabled=list.length<2;updateReferencePlayer()}requestAnimationFrame(()=>{fitFrame($('targetstage'));fitFrame($('refstage'))})};
$('compare').onclick=()=>{if(compare){closeReference();return}if(!referenceAssets().length){notify('本题没有参考素材');return}compare=true;showReference();renderShelf();setShelf(false,true)};
const beforeReferenceShelf=renderShelf;renderShelf=function(){beforeReferenceShelf();[...$('assets').querySelectorAll('.asset')].forEach((card,i)=>{const previous=card.onclick;const asset=task()?.assets[i];if(asset?.error)card.title=asset.label+'：'+asset.error;card.ondblclick=null;card.onclick=e=>{if(e.ctrlKey||e.metaKey||e.shiftKey){previous(e);return}const a=task()?.assets[i];if(a?.role==='target_video'){$('targetviewer').scrollIntoView({block:'nearest'});return}if(a)selectReference(a.id)};card.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();card.click()}}})};
document.addEventListener('keydown',e=>{if(e.key==='Escape')e.r2vOverlayOpen=!!document.querySelector('.modal:not(.hidden),.kind-menu:not(.hidden),.marker-menu,.asset-menu,details[open]')},true);
document.addEventListener('keydown',e=>{if(e.key==='Escape'){document.querySelectorAll('details[open]').forEach(n=>n.open=false);document.querySelectorAll('.kind-menu').forEach(n=>n.classList.add('hidden'));/* Esc dismisses overlays/fullscreen; reference closes explicitly, never as a side effect. */}});
document.addEventListener('fullscreenchange',()=>{if(document.fullscreenElement===$('targetviewer'))$('targetviewer').append(sharedDeck);else if(!document.fullscreenElement)$('viewergrid').after(sharedDeck);updateReferencePlayer();requestAnimationFrame(()=>{fitFrame($('targetstage'));fitFrame($('refstage'))})});
// Native select popups can swallow physical M/F8. Use an in-page type menu instead.
const kindWrap=el('div','marker-kind-wrap'),kindButton=el('button','marker-kind','◆ 切镜 ▾'),kindMenu=el('div','menu kind-menu hidden');kindButton.id='marker-kind-button';kindButton.setAttribute('aria-expanded','false');kindWrap.append(kindButton,kindMenu);type.before(kindWrap);type.classList.add('hidden');
for(const [key,meta] of Object.entries(MARK_TYPES)){const b=el('button','',meta.symbol+' '+meta.name);b.onclick=()=>{type.value=key;kindButton.textContent=meta.symbol+' '+meta.name+' ▾';kindMenu.classList.add('hidden');kindButton.setAttribute('aria-expanded','false');kindButton.focus()};kindMenu.append(b)}
kindButton.onclick=()=>{const open=kindMenu.classList.contains('hidden');kindMenu.classList.toggle('hidden',!open);kindButton.setAttribute('aria-expanded',String(open))};
document.addEventListener('click',e=>{if(!kindWrap.contains(e.target)){kindMenu.classList.add('hidden');kindButton.setAttribute('aria-expanded','false')}});
// Keep secondary actions out of the main playback row.
toolsSummary.textContent='⋯';toolsSummary.title='声音、速度、定位和时间点操作';toolsSummary.setAttribute('aria-label','更多播放与时间点操作');
controls.append(undoMark,copyMarks);undoMark.textContent='撤销上一点';copyMarks.textContent='复制时间点';
const speedOptions=el('div','speed-options');speedOptions.append(el('span','','速度 '));for(const rate of [.25,.5,1,1.5,2]){const b=el('button','',rate+'×');b.onclick=()=>{$('speed').value=rate;const v=target();if(v)v.playbackRate=rate};speedOptions.append(b)}$('speed').classList.add('hidden');controls.append(speedOptions);
const oldCompactPlayer=updatePlayer;updatePlayer=function(){oldCompactPlayer();addMark.textContent='＋ 打点';addMark.title='记录当前画面时间 · M / F8';play.title='点击画面或空格播放 / 暂停';markStatus.textContent=markPending.has(current)?'时间点保存中…':marksFor().length?marksFor().length+' 个时间点 · M / F8继续记录':'拖动即暂停 · M / F8打点';};
// Only selection-related controls are shown when needed; every asset stays clickable for viewing.
const selectAssets=el('button','quiet','选择素材');selectAssets.id='select-assets';selectAssets.setAttribute('aria-expanded','false');shelfHead.insertBefore(selectAssets,shelfToggle);
selectAssets.onclick=()=>{const on=$('assets').classList.toggle('selection-mode');$('all').style.display=on?'inline-block':'';selectAssets.textContent=on?'完成选择':'选择素材';selectAssets.setAttribute('aria-expanded',String(on));setShelf(true,true)};
shelfTitle.textContent='参考素材 · 点开查看，再点关闭';
// Identity and folder operations belong to one task menu, rather than separate permanent buttons.
const taskMenu=el('details','mini-menu'),taskSummary=el('summary','','⋯'),taskItems=el('div','menu');taskSummary.setAttribute('aria-label','本题操作');taskSummary.title='本题编号与下载文件夹';taskMenu.append(taskSummary,taskItems);panelHeader.querySelector('.actions').prepend(taskMenu);taskItems.append(identityButton);identityButton.textContent='修改行号 / 备注';const taskFolder=el('button','','打开本题下载文件夹');taskFolder.onclick=()=>{taskMenu.open=false;apiAction('locate',{task:current}).catch(e=>notify(e.message,true))};taskItems.append(taskFolder);identityButton.addEventListener('click',()=>taskMenu.open=false);
// Explicit start/stop intent plus a request lock; rendering can never re-enable a pending request.
let downloadPending=false,downloadNotice='',downloadError=false;
const downloadFeedback=el('div','download-feedback');downloadFeedback.id='download-feedback';downloadFeedback.setAttribute('role','status');panelHeader.after(downloadFeedback);
const topActions=document.querySelector('.top>.actions');topActions.insertBefore($('start'),topActions.querySelector('details'));
async function requestDownload(intent){if(!(state.ui_protocol>=270))throw Error('后台仍是旧版本，请完全退出工具再启动新版，不要只刷新网页。');if(downloadPending)return;downloadPending=true;downloadError=false;downloadNotice=intent==='stop'?'正在停止抓取…':'正在提交抓取…';syncWorkflow();try{const result=await apiAction('start',{intent});await reloadSnapshot();downloadNotice=result.message|| (intent==='stop'?'已请求停止':'抓取已启动');return result}catch(e){downloadNotice=e.message;downloadError=true;throw e}finally{downloadPending=false;syncWorkflow()}}
const beforeDownloadSync=syncWorkflow;syncWorkflow=function(){beforeDownloadSync();const b=$('start');b.disabled=downloadPending||!!state.parsing||state.download_state==='stopping';b.classList.toggle('pending',downloadPending);b.textContent=downloadPending?'请稍候…':state.download_state==='stopping'?'停止中…':state.parsing?'识别中…':state.busy?'停止抓取':state.tasks.length&&state.tasks.every(t=>t.ready===t.total)?'检查素材':'抓取素材';downloadFeedback.textContent=(downloadPending||downloadError?downloadNotice:state.download_message||downloadNotice)||'';downloadFeedback.classList.toggle('error',downloadError||state.download_state==='error');if(lastRevision!==null&&!(state.ui_protocol>=270)){downloadFeedback.textContent='后台仍是旧版：请完全退出工具，再启动新版；只刷新网页不能更新后台。';downloadFeedback.classList.add('error')}};
$('start').onclick=async()=>{if(downloadPending)return;workflow.queuedDownload=false;if(!state.tasks.length){$('add').click();return}try{if(!state.busy&&state.tasks.every(t=>t.ready===t.total)){downloadPending=true;syncWorkflow();try{await apiAction('refresh');await reloadSnapshot()}finally{downloadPending=false;syncWorkflow()}if(state.tasks.every(t=>t.ready===t.total)){downloadNotice='本批素材已齐全，可以直接查看或复制。';downloadError=false;syncWorkflow();return}}await requestDownload(state.busy?'stop':'start')}catch(e){notify(e.message,true)}};
showReference();renderShelf();syncWorkflow();updatePlayer();
// Reference thumbnails stay reachable as a compact filmstrip, rather than disappearing in review mode.
setShelf=function(open,manual=false){$('assets').classList.remove('hidden');$('assets').classList.toggle('compact-shelf',!open);shelfToggle.textContent=open?'缩小缩略图':'放大缩略图';shelfToggle.setAttribute('aria-expanded',String(open));if(manual)shelfExplicit=open;requestAnimationFrame(()=>{fitFrame($('targetstage'));fitFrame($('refstage'))})};
shelfToggle.onclick=()=>setShelf($('assets').classList.contains('compact-shelf'),true);setShelf(false);
// Enlarge the comparison as a unit; enlarging must not make the reference disappear.
const reviewCanvas=el('div','review-canvas');reviewCanvas.id='review-canvas';$('viewergrid').before(reviewCanvas);reviewCanvas.append($('viewergrid'),sharedDeck);
const beforeFullscreenReference=showReference;showReference=function(){beforeFullscreenReference();$('fullscreen').textContent=document.body.classList.contains('focus-media')?'还原布局':compare?'放大对照':'放大目标'};
$('fullscreen').onclick=async()=>{if(document.fullscreenElement){await document.exitFullscreen();return}if(document.body.classList.contains('focus-media')){document.body.classList.remove('focus-media');showReference();return}const expanded=compare?reviewCanvas:$('targetviewer');try{if(!expanded.requestFullscreen)throw Error();await expanded.requestFullscreen()}catch(e){document.body.classList.add('focus-media');$('fullscreen').textContent='还原布局'}requestAnimationFrame(()=>{fitFrame($('targetstage'));fitFrame($('refstage'))})};
const exitExpanded=el('button','','退出大画面 · Esc');exitExpanded.id='exit-expanded';exitExpanded.onclick=()=>{if(document.fullscreenElement)document.exitFullscreen();else{document.body.classList.remove('focus-media');showReference()}};controls.append(exitExpanded);
const beforeExpandedPlayer=updatePlayer;updatePlayer=function(){beforeExpandedPlayer();exitExpanded.classList.toggle('hidden',!document.fullscreenElement&&!document.body.classList.contains('focus-media'))};
showReference();updatePlayer();
document.addEventListener('fullscreenchange',()=>updatePlayer());
const beforeCopyLabelSync=syncWorkflow;syncWorkflow=function(){beforeCopyLabelSync();$('copytext').textContent=mode==='machine'?'复制机标':'复制核对稿'};syncWorkflow();
function placePlayerTools(){if(!tools.open)return;const r=tools.getBoundingClientRect(),width=Math.min(286,innerWidth-16);controls.style.position='fixed';controls.style.width=width+'px';controls.style.left=Math.max(8,Math.min(r.left,innerWidth-width-8))+'px';controls.style.right='auto';controls.style.bottom='auto';controls.style.maxHeight=(innerHeight-16)+'px';controls.style.overflowY='auto';const height=controls.getBoundingClientRect().height;controls.style.top=Math.max(8,Math.min(r.top-height-8,innerHeight-height-8))+'px'}
tools.addEventListener('toggle',placePlayerTools);window.addEventListener('resize',placePlayerTools);document.addEventListener('scroll',()=>{if(tools.open)tools.open=false},true);
// Adding the first marker must not move the playback/record hit areas under the mouse.
markbar.append(chips);
window.addEventListener('pointerup',()=>setTimeout(()=>pressedMarkTime=null,0));window.addEventListener('blur',()=>pressedMarkTime=null);

chips.addEventListener('wheel',e=>{if(chips.scrollWidth>chips.clientWidth){e.preventDefault();chips.scrollLeft+=e.deltaY||e.deltaX}},{passive:false});
