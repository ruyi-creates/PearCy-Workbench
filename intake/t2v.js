/* T2V editor: six-column review, AI drafts and task-scoped saves. */
const TV2_SECTIONS = ['基调', '场景', '主体', '画面元素', '总结', '自然指令'];
const sectionTimers = new Map();
const sectionWrites = new Map();
const acknowledgedSections = new Map();
const sectionErrors = new Map();
const pendingFits = new Set();
let sectionNavigationBusy = false; /* api() 会在批次切换期间上锁；const 会抛 readonly 赋值错误 */
let geometryFrame = 0;
let fitFrame = 0;
let lastReadOnly = null;
const aiDraftCache = new Map();
const dirtySectionRuns = new Map();
const acknowledgedSectionRuns = new Map();

function plainSectionRuns(values) {
 return Object.fromEntries(TV2_SECTIONS.map(name => [name, values[name] ? [{text:values[name], color:'black'}] : []]));
}

function defaultDocument(owner) {
 return owner.project !== 't2v' ? 'machine' : owner.mark_c_sections ? 'markc' : 'sections';
}

function isAlternate(owner) {
 return owner.mark_c_sections ? docMode === 'sections' : docMode === 'markc';
}

function sectionRuns(owner) {
 const values = sectionValues(owner);
 const source = isAlternate(owner) ? owner.alternate_runs : owner.section_runs;
 if (!source || typeof source !== 'object') return plainSectionRuns(values);
 const valid = TV2_SECTIONS.every(name => Array.isArray(source[name]) &&
  source[name].every(run => typeof run?.text === 'string' && R2VRichText.colorHex(run.color)) &&
  source[name].map(run => run.text).join('') === values[name]);
 return valid ? source : plainSectionRuns(values);
}

function readSectionEditor(area) {
 return R2VRichText.read(area);
}

function normalizeSections(source) {
 const safe = source && typeof source === 'object' ? source : {};
 return Object.fromEntries(TV2_SECTIONS.map(name => [name, typeof safe[name] === 'string' ? safe[name] : '']));
}

function sectionHasContent(values) {
 return !!values && typeof values === 'object' &&
  TV2_SECTIONS.some(name => typeof values[name] === 'string' && values[name].trim());
}

/* 主槽被标C 原稿占用时，标注态落到 alternate 槽；否则质检态落到 alternate 槽。
   与下面的 isAlternate() 必须一致，否则补底稿会写错槽。 */
function alternateSlotFor(owner, mode) {
 return owner && owner.mark_c_sections ? mode === 'annotate' : mode === 'quality';
}

function slotState(owner, alternate) {
 const saved = alternate ? owner.alternate_sections : owner.sections;
 const flag = alternate ? owner.alternate_saved : owner.sections_saved;
 // 旧快照没有标志位时退回「有内容即视为已初始化」。
 return {saved, initialised: flag === undefined ? sectionHasContent(saved) : !!flag};
}

/* 标注工作稿当前的值：已保存就用它（空也算），没保存过就用机标。 */
function annotatedValues(owner) {
 const {saved, initialised} = slotState(owner, alternateSlotFor(owner, 'annotate'));
 return initialised ? normalizeSections(saved) : normalizeSections(owner.machine_sections || {});
}

/* 质检工作稿底稿：人标原稿 > 标注工作稿 > 机标。
 * 规格明确"质检看人标"——质检员的工作底稿必须来自人标原稿（mark_c_sections），
 * 不能拿标注稿当底稿（否则质检员看到的其实是标注员的产出，而非原始人标）。 */
function qualityValues(owner) {
 if (owner.mark_c_sections) return normalizeSections(owner.mark_c_sections);
 return annotatedValues(owner);
}

/* 工作稿取值：
   标注工作稿 ← 机标稿（不存在时深拷贝）
   质检工作稿 ← 当前标注工作稿（不存在时深拷贝，标注稿也没有再退到机标）
   已初始化的一律照原样返回——六栏全空是用户清空的结果，不能被底稿回灌。 */
function sectionValues(task) {
 const alternate = isAlternate(task);
 const {saved, initialised} = slotState(task, alternate);
 if (initialised) return normalizeSections(saved);
 if (docMode === 'markc') return annotatedValues(task);
 return normalizeSections(task.machine_sections || {});
}

function sectionsPreview(task) {
 const values = sectionValues(task);
 return TV2_SECTIONS.map(name => '## '+name+'\n'+values[name]).join('\n\n');
}

function sectionColumns(task) {
 const start = task.tv2_meta?.output_start === 'F' ? 70 : 72;
 return TV2_SECTIONS.map((_, index) => String.fromCharCode(start + index));
}

function mergeSectionSnapshot(task) {
 for (const [suffix, textKey, runKey] of [['','sections','section_runs'],[':alternate','alternate_sections','alternate_runs']]) {
  const key = task.id + suffix;
  const acknowledged = acknowledgedSections.get(key);
  const runs = acknowledgedSectionRuns.get(key);
  if (acknowledged && JSON.stringify(task[textKey]) === JSON.stringify(acknowledged) &&
      JSON.stringify(task[runKey]) === JSON.stringify(runs)) {
   acknowledgedSections.delete(key);
   acknowledgedSectionRuns.delete(key);
  }
  task[textKey] = dirtySections.get(key) || acknowledgedSections.get(key) || task[textKey];
  task[runKey] = dirtySectionRuns.get(key) || acknowledgedSectionRuns.get(key) || task[runKey];
 }
}

function syncSectionStatus() {
 const status = $('sections-status');
 if (!status) return;
 const id = task().id + (isAlternate(task()) ? ':alternate' : '');
 const failure = sectionErrors.has(id);
 status.textContent = failure ? '保存失败' : sectionWrites.has(id) ? '保存中…'
  : dirtySections.has(id) ? '待保存' : (isAlternate(task()) ? task().alternate_sections : task().sections) ? '已保存' : '待编辑';
 status.dataset.state = failure ? 'error' : dirtySections.has(id) ? 'pending' : 'ready';
 $('sections-retry').hidden = !failure;
 if (lastReadOnly !== sectionNavigationBusy) {
  lastReadOnly = sectionNavigationBusy;
  $('sections-doc').querySelectorAll('.sec-input').forEach(area => area.contentEditable = sectionNavigationBusy ? 'false' : 'true');
 }
}

function stageSections(id, values, autosave = true, runs = null) {
 const next = {...values};
 const owner = tasks.find(item => item.id === id);
 if (!owner) return;
 const nextRuns = runs || plainSectionRuns(next);
 const alternate = isAlternate(owner);
 if (alternate) {
  owner.alternate_sections = next;
  owner.alternate_runs = nextRuns;
  id += ':alternate';
 } else {
  owner.sections = next;
  owner.section_runs = nextRuns;
 }
 dirtySections.set(id, next);
 dirtySectionRuns.set(id, nextRuns);
 sectionErrors.delete(id);
 clearTimeout(sectionTimers.get(id));
 sectionTimers.delete(id);
 if (autosave) {
  sectionTimers.set(id, setTimeout(() => {
   sectionTimers.delete(id);
   persistSections(id, next).catch(() => {});
  }, 450));
 }
 syncSectionStatus();
}

function persistSections(id, values, restore = false) {
 const pending = sectionWrites.get(id);
 if (pending?.values === values) return pending.promise;
 const baseId = id.replace(/:alternate$/, '');
 const alt = id.endsWith(':alternate');
 const owner = tasks.find(item => item.id === baseId);
 const fallbackRuns = alt ? owner?.alternate_runs : owner?.section_runs;
 const runs = dirtySectionRuns.get(id) || fallbackRuns || plainSectionRuns(values);
 const entry = {values, runs};
 entry.promise = serialSave('sections:'+id, async () => {
  try {
   await api('save_sections', {task:id.replace(/:alternate$/, ''), alternate:id.endsWith(':alternate'), sections:values, runs, restore});
   acknowledgedSections.set(id, values);
   acknowledgedSectionRuns.set(id, runs);
   if (dirtySections.get(id) === values) {
    dirtySections.delete(id);
    if (dirtySectionRuns.get(id) === runs) dirtySectionRuns.delete(id);
    sectionErrors.delete(id);
   }
  } catch (error) {
   if (dirtySections.get(id) === values) sectionErrors.set(id, error.message);
   throw error;
  } finally {
   if (sectionWrites.get(id) === entry) sectionWrites.delete(id);
   syncSectionStatus();
  }
 });
 sectionWrites.set(id, entry);
 syncSectionStatus();
 return entry.promise;
}

const ensuredCopies = new Set();

function runsMatch(runs, values) {
 if (!runs || typeof runs !== 'object') return null;
 const ok = TV2_SECTIONS.every(name => Array.isArray(runs[name]) &&
  runs[name].every(run => typeof run?.text === 'string' && R2VRichText.colorHex(run.color)) &&
  runs[name].map(run => run.text).join('') === values[name]);
 return ok ? runs : null;
}

/* 底稿补齐：只补「缺失」的那一份，已存在的绝不覆盖。
   标注工作稿 ← 机标稿；质检工作稿 ← 当前标注工作稿（连同富文本颜色一起深拷贝）。
   返回 true 表示这次真的新建了一份，调用方据此决定是否重绘。 */
async function ensureWorkCopy(owner, mode) {
 if (!owner || owner.project !== 't2v' || !owner.id) return false;
 const target = mode === 'quality' || mode === 'annotate'
  ? mode : (isAlternate(owner) ? 'quality' : 'annotate');
 const alternate = alternateSlotFor(owner, target);
 if (slotState(owner, alternate).initialised) return false;
 const key = owner.id + ':' + target;
 if (ensuredCopies.has(key)) return false;
 ensuredCopies.add(key);
 const values = target === 'quality'
  ? qualityValues(owner)
  : normalizeSections(owner.machine_sections || {});
 const runs = target === 'quality'
  ? (runsMatch(owner.section_runs, values) || plainSectionRuns(values))
  : plainSectionRuns(values);
 try {
  await api('save_sections', {task: owner.id, alternate, sections: values, runs});
  if (alternate) {
   owner.alternate_sections = values; owner.alternate_runs = runs; owner.alternate_saved = true;
  } else {
   owner.sections = values; owner.section_runs = runs; owner.sections_saved = true;
  }
  return true;
 } catch (error) {
  ensuredCopies.delete(key);
  return false;
 }
}

async function flushSections(onlyId) {
 const ids = onlyId ? [onlyId, onlyId+':alternate'] : [...dirtySections.keys()];
 for (const id of ids) {
  while (dirtySections.has(id)) {
   clearTimeout(sectionTimers.get(id));
   sectionTimers.delete(id);
   await persistSections(id, dirtySections.get(id));
  }
 }
}

function fitSectionArea(area) {
 if (!area.offsetWidth) return;
 area.style.height = 'auto';
 area.style.height = Math.max(36, area.scrollHeight + 2) + 'px';
}

function scheduleFit(area) {
 pendingFits.add(area);
 if (fitFrame) return;
 fitFrame = requestAnimationFrame(() => {
  fitFrame = 0;
  for (const item of pendingFits) fitSectionArea(item);
  pendingFits.clear();
  notifySectionGeometry();
 });
}

function updateChapterNavigation() {
 const host = $('sections-doc');
 if (host.hidden) return;
 const top = host.getBoundingClientRect().top;
 const cards = [...host.querySelectorAll('.sec-card')];
 if (!cards.length) return;
 let active = cards.findIndex(card => card.getBoundingClientRect().bottom > top + 32);
 if (active < 0) active = cards.length - 1;
 if (host.scrollHeight > host.clientHeight && host.scrollTop >= host.scrollHeight - host.clientHeight - 2) {
  active = cards.length - 1;
 }
 [...$('sections-chapters').children].forEach((button, index) => {
  if (index === active) button.setAttribute('aria-current', 'location');
  else button.removeAttribute('aria-current');
 });
}

function notifySectionGeometry() {
 if (geometryFrame) return;
 geometryFrame = requestAnimationFrame(() => {
  geometryFrame = 0;
  $('sections-doc').dispatchEvent(new Event('scroll'));
 });
}

function fitAllSectionAreas() {
 const host = $('sections-doc');
 if (host.hidden || !host.clientWidth) return;
 host.querySelectorAll('.sec-input[data-sec]').forEach(fitSectionArea);
 notifySectionGeometry();
}

/* 统一"原稿对照"面板（§6.3）：全文只此一处。展开时把六个原稿栏并排显示，
 * 收起时只留一行入口。标注工作稿显示机标，人标工作稿显示人标原稿。
 * 机标/AI 初稿栏附"采纳"按钮，供用户按字段取原稿填入工作稿。 */
function syncSourcePanel(owner) {
 const host = $('sections-doc');
 const panel = host.querySelector('.sections-source');
 if (!panel) return;
 const body = panel.querySelector('.sections-source-body');
 if (!body) return;
 body.replaceChildren();
 const isMarkc = docMode === 'markc';
 const source = isMarkc ? (owner.mark_c_sections || {}) : (owner.machine_sections || {});
 TV2_SECTIONS.forEach(name => {
  const row = document.createElement('div');
  row.className = 'sections-source-row';
  const title = document.createElement('span');
  title.className = 'sections-source-title';
  const sourceText = source[name] || '';
  title.textContent = name + '：';
  const text = document.createElement('div');
  text.className = 'sections-source-text';
  text.textContent = sourceText || '（空）';
  row.append(title, text);
  // 采纳按钮：只在标注工作稿且原稿非空时显示，允许用户把原稿填入工作稿。
  if (!isMarkc && sourceText.trim()) {
   const adopt = document.createElement('button');
   adopt.type = 'button';
   adopt.className = 'sections-source-adopt';
   adopt.textContent = '采纳此栏';
   adopt.onclick = () => adoptSource([name], 'machine');
   row.append(adopt);
  }
  body.append(row);
 });
}

let sectionHistoryPanel=null;
function closeSectionHistory(){
 sectionHistoryPanel?.remove();
 sectionHistoryPanel=null;
}
async function openSectionHistory(){
 if(sectionHistoryPanel){closeSectionHistory();return;}
 const owner=task(), mode=docMode, alternate=isAlternate(owner);
 const own=()=>current===owner.id&&docMode===mode;
 try{
  const result=await api('sections_versions',{task:owner.id,alternate});
  if(!own()||sectionHistoryPanel)return;
  const entries=JSON.parse(result.message);
  const host=$('sections-doc');
  const panel=document.createElement('section');
  panel.className='quality-history sections-history';
  panel.setAttribute('aria-label','六栏稿历史');
  const controls=document.createElement('div');
  const choices=document.createElement('select');
  choices.setAttribute('aria-label','六栏稿历史版本');
  for(const [index,entry] of entries.entries()){
   const option=document.createElement('option');
   option.value=String(index);
   option.textContent=new Date(entry.time*1000).toLocaleString();
   choices.append(option);
  }
  const restore=document.createElement('button');
  restore.textContent='恢复此版本';restore.disabled=!entries.length;
  const close=document.createElement('button');
  close.textContent='返回六栏';close.onclick=closeSectionHistory;
  const preview=document.createElement('div');
  preview.className='quality-history-preview';
  const render=()=>{
   preview.replaceChildren();
   const doc=entries[Number(choices.value)]?.document;
   if(!doc){preview.textContent='本栏稿件暂无历史版本';return;}
   for(const name of TV2_SECTIONS){
    const title=document.createElement('h3');
    title.textContent=name;
    const text=document.createElement('div');
    R2VRichText.write(text,doc.sections[name],doc.runs[name]);
    if(doc.sections[name]!==sectionValues(task())[name])title.textContent+=' · 正文有变化';
    preview.append(title,text);
   }
  };
  restore.onclick=async()=>{
   const doc=entries[Number(choices.value)]?.document;
   if(!doc||!own())return;
   restore.disabled=true;
   try{
    await flushSections(owner.id);
    if(!own())return;
    stageSections(owner.id,doc.sections,false,doc.runs);
    const slot=owner.id+(alternate?':alternate':'');
    closeSectionHistory();
    renderSections();
    await persistSections(slot,dirtySections.get(slot),true);
    note('已恢复六栏稿，恢复前版本已存入历史');
   }catch(error){note('恢复六栏失败：'+error.message);}
   finally{restore.disabled=false;}
  };
  choices.onchange=render;
  controls.append(choices,restore,close);
  panel.append(controls,preview);
  const rect=host.getBoundingClientRect();
  Object.assign(panel.style,{position:'fixed',inset:'auto',left:rect.left+'px',top:rect.top+'px',
   width:rect.width+'px',height:rect.height+'px'});
  document.body.append(panel);sectionHistoryPanel=panel;
  render();
 }catch(error){note('无法读取六栏历史：'+error.message);}
}
document.addEventListener('pearcy-page-change',closeSectionHistory);
window.addEventListener('resize',closeSectionHistory);
document.addEventListener('keydown',event=>{
 if(event.key==='Escape'&&sectionHistoryPanel){event.preventDefault();event.stopImmediatePropagation();closeSectionHistory();}
},true);

function renderSections() {
 const host = $('sections-doc');
 const owner = task();
 const values = sectionValues(owner);
 const richValues = sectionRuns(owner);
 const cols = sectionColumns(owner);
 const key = owner.id + ':' + docMode;
 const switched = host.dataset.taskKey !== key;
 if(switched)closeSectionHistory();
 if (host.querySelectorAll('.sec-card').length !== TV2_SECTIONS.length) {
  host.dataset.taskKey = key;
  host.replaceChildren();
  // 统一原稿对照入口（§6.3）：全文只此一处，展开时按当前字段逐栏显示原稿。
  const sourcePanel = document.createElement('details');
  sourcePanel.className = 'sections-source';
  sourcePanel.innerHTML =
    '<summary>原稿对照</summary>' +
    '<div class="sections-source-body"></div>';
  host.append(sourcePanel);
  TV2_SECTIONS.forEach((name, index) => {
   const card = document.createElement('section');
   card.className = 'sec-card';
   card.dataset.sec = name;
   const head = document.createElement('div');
   head.className = 'sec-head';
   const col = document.createElement('span');
   col.className = 'sec-col';
   col.textContent = cols[index];
   const title = document.createElement('span');
   title.className = 'sec-title';
   title.textContent = name;
   const copy = document.createElement('button');
   copy.type = 'button';
   copy.className = 'sec-copy';
   copy.textContent = '复制';
   copy.setAttribute('aria-label', '复制'+name);
   copy.onclick = () => copySection(name, copy);
   head.append(col, title, copy);
   const edit = document.createElement('div');
   edit.className = 'sec-edit';
   edit.id = 'section-editor-'+index;
   const area = document.createElement('div');
   area.id = 't2v-section-'+index;
   area.dataset.sec = name;
   area.className = 'sec-input';
   area.contentEditable = 'true';
   area.spellcheck = false;
   area.setAttribute('role', 'textbox');
   area.setAttribute('aria-multiline', 'true');
   area.setAttribute('aria-label', '输入'+name+'，可切换文字颜色');
   area.dataset.placeholder = '输入'+name;
   R2VRichText.bind(area);
   area.oninput = () => {
    const active = task();
    if (!active) return;
    const rich = readSectionEditor(area);
    stageSections(active.id, {...sectionValues(active), [name]:rich.text}, true,
     {...sectionRuns(active), [name]:rich.runs});
    area.dataset.richKey = JSON.stringify(rich.runs);
    scheduleFit(area);
   };
   edit.append(area);
   card.append(head, edit);
   host.append(card);
  });
  host.addEventListener('keydown', handleSectionKeys);
  host.scrollTop = 0;
  requestAnimationFrame(fitAllSectionAreas);
 }
 host.dataset.taskKey = key;
 for (const card of host.querySelectorAll('.sec-card')) {
  const name = card.dataset.sec;
  const area = card.querySelector('.sec-input[data-sec]');
  card.querySelector('.sec-col').textContent = cols[TV2_SECTIONS.indexOf(name)];
  const richKey = JSON.stringify(richValues[name]);
  const slotKey = owner.id + (isAlternate(owner) ? ':alternate' : '');
  const busyEditing = !switched && (
   document.activeElement === area ||
   area.dataset.composing === '1' ||
   dirtySections.has(slotKey)
  );
  if (!busyEditing && (area.dataset.richKey !== richKey || readSectionEditor(area).text !== values[name])) {
   R2VRichText.write(area, values[name], richValues[name]);
   area.dataset.richKey = richKey;
  }
  scheduleFit(area);
 }
 // 统一"原稿对照"入口：展开时把六个原稿栏并排显示，收起时只留一行入口。
 syncSourcePanel(owner);
 const warning = owner.section_warnings?.join('\n') || '';
 $('sections-warning').hidden = !warning || !owner.machine?.trim();
 $('sections-warning').title = warning;
 // 就地修正（§4.3）：只有拿得到来源坐标的 T2V 任务才显示，否则无从对照。
 $('t2v-remap').hidden = owner.project !== 't2v' || !owner.provenance;

 if (switched) host.scrollTop = 0;
 syncSectionStatus();
 // 该工作稿还没初始化就先补一份：用户一打开看到的就是底稿内容，而不是空槽位。
 ensureWorkCopy(owner, isAlternate(owner) ? 'quality' : 'annotate').then(copied => {
  if (!copied || task()?.id !== owner.id) return;
  renderSections();
 }).catch(() => {});
}

function setSectionFold(card, folded) { /* §6.3 删折叠：正文始终展开，此函数保留为空。 */ }

async function copySection(name, button) {
 const owner = task();
 if (!owner.id || button?.disabled) return;
 const sections = sectionValues(owner);
 const runs = {...sectionRuns(owner)};
 const editor = button?.closest('.sec-card')?.querySelector('.sec-input');
 if (editor && editor.dataset.sec === name) {
  const visible = readSectionEditor(editor);
  sections[name] = visible.text;
  runs[name] = visible.runs;
 }
 if (button) button.disabled = true;
 try {
  const result = await api('copy_sections_rich', {task:owner.id, field:name, sections, runs,
   target:R2VRichText.getCopyTarget()});
  note(result.message);
 } catch (error) {
  note(error.message);
 } finally {
  if (button) button.disabled = false;
 }
}

function sectionAreaList() {
 return [...$('sections-doc').querySelectorAll('.sec-input[data-sec]')];
}

function focusSection(index) {
 const area = sectionAreaList()[index];
 if (!area) return;
 area.focus();
 area.scrollIntoView({block:'nearest'});
}

function handleSectionKeys(event) {
 const area = event.target.closest?.('.sec-input[data-sec]');
 if (!area) return;
 if (event.altKey && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
  event.preventDefault();
  const index = sectionAreaList().indexOf(area) + (event.key === 'ArrowDown' ? 1 : -1);
  if (index >= 0 && index < TV2_SECTIONS.length) focusSection(index);
 } else if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
  event.preventDefault();
  copySection(area.dataset.sec, area.closest('.sec-card').querySelector('.sec-copy'));
 }
}

async function adoptSource(names, kind) {
 const owner = task();
 if (!owner || owner.project !== 't2v' || !names.length) return;
 if (kind !== 'ai' && kind !== 'machine') { note('标C 只在页栏里整篇对照，不提供采纳'); return; }
 const source = kind === 'ai' ? (aiDraftCache.has(owner.id) ? aiDraftCache.get(owner.id) : owner.ai_draft)
  : owner.machine_sections;
 if (!source) { note('本题没有该来源的对照内容'); return; }
 const mode = docMode;
 try {
  await flushSections(owner.id);
  if (task().id !== owner.id || docMode !== mode) return;
  const next = {...sectionValues(task())};
  for (const name of names) next[name] = source[name] || '';
  const runs = {...sectionRuns(task())};
  for (const name of names) runs[name] = plainSectionRuns(next)[name];
  stageSections(owner.id, next, false, runs);
  await flushSections(owner.id);
  renderSections();
  note('已采纳 '+names.length+' 栏到核对稿');
 } catch (error) { note(error.message); }
}

async function copySections(nextTask = false, rich = false) {
 const owner = task();
 if (owner.project !== 't2v') return;
 const id = owner.id;
 const values = sectionValues(owner);
 const runs = sectionRuns(owner);
 const cols = sectionColumns(owner);
 /* §6.4 主按钮 = copy-sections-main（按角色命名），菜单里的 rich/plain 复用各自 id。 */
 const button = $('copy-sections-main');
 if (button.disabled) return;
 button.disabled = true;
 const active = document.activeElement;
 try {
  await flushSections(id);
  const action = rich ? 'copy_sections_rich' : 'copy_sections_tsv';
  const payload = {task:id, sections:values};
  if (rich) { payload.runs = runs; payload.target = R2VRichText.getCopyTarget(); }
  const result = await api(action, payload);
  note((docMode==='markc'?'标C 六列 · ':'')+(owner.name||owner.sample||'本题')
   +' · 从 '+cols[0]+' 列粘贴。'+result.message
   +(owner.mark_c_sections ? ' 注意：本行有标C，粘回会覆盖标注同学成果。' : ''));
  if (active?.isConnected) active.focus({preventScroll:true});
  if (nextTask) {
   const index = tasks.findIndex(item => item.id === id);
   const following = tasks[index + 1];
   if (following) changeTask(following.id);
  }
 } catch (error) {
  note(error.message);
 } finally {
  button.disabled = false;
 }
}

/* v4.5.6：原始标C 不被编辑覆盖，一键把共用六栏还原成本行粘贴进来的成果。 */
function resetToMarkC() {
 const owner = task();
 const source = owner?.mark_c_sections;
 if (!owner || owner.project !== 't2v' || !source) return;
 const values = Object.fromEntries(TV2_SECTIONS.map(
  name => [name, typeof source[name] === 'string' ? source[name] : '']));
 stageSections(owner.id, values);
 renderSections();
 note('质检稿已恢复为标注原稿');
}

function initT2VEditor() {
 const host = $('sections-doc');
 R2VRichText.bindToolbar((color, area) => {
  note((R2VRichText.LABELS[color] || color) + (area ? '已应用；选区与后续输入会随本题保存' : '已选中；点击六栏后输入即可使用'));
 });
 TV2_SECTIONS.forEach((name, index) => {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = name;
  button.onclick = () => {
   const card = host.querySelectorAll('.sec-card')[index];
   if (!card) return;
   host.scrollTop += card.getBoundingClientRect().top - host.getBoundingClientRect().top - 3;
   updateChapterNavigation();
   card.querySelector('.sec-input[data-sec]')?.focus({preventScroll:true});
  };
  $('sections-chapters').append(button);
 });
 host.addEventListener('scroll', updateChapterNavigation, {passive:true});
 let width = 0;
 new ResizeObserver(() => {
  if (host.clientWidth === width) return;
  width = host.clientWidth;
  fitAllSectionAreas();
 }).observe(host);
 $('sections-status').onclick = openSectionHistory;
 $('sections-retry').onclick = () => flushSections(current).catch(error => note(error.message));
 $('sections-reset').onclick = () => {
  const owner = task();
  if (owner.project !== 't2v' || !owner.machine?.trim()) return;
  showDialog('<h2>重置六栏</h2><p>将本题六栏恢复为机标原文。</p><div class="buttons"><button id="section-reset-cancel">取消</button><button id="section-reset-confirm" class="btn yellow">重置</button></div>', () => {
   $('section-reset-cancel').onclick = hideDialog;
   $('section-reset-confirm').onclick = async () => {
    hideDialog();
    stageSections(owner.id, sectionValues({machine_sections:owner.machine_sections}), false);
    renderDocs();
    try { await flushSections(owner.id); note('本题六栏已恢复为机标'); }
    catch (error) { note(error.message); }
   };
  });
 };
 $('sections-archive').onclick = async () => {
  try { await flushSections(); const result = await api('write_tv2_archive'); note(result.message); }
  catch (error) { note(error.message); }
 };
 $('t2v-remap').onclick = () => openRemapDialog().catch(error => note(error.message));
 $('sections-warning').onclick = () => {
  const warning = task().section_warnings || [];
  showDialog('<h2>机标检查</h2><p>'+warning.map(esc).join('<br>')+'</p><div class="buttons"><button id="close-section-warning">返回</button></div>',
   () => $('close-section-warning').onclick = hideDialog);
 };
 $('sections-add-machine').onclick = () => {
  const owner = task();
  showDialog('<h2>补录机标原文</h2><label>粘贴含章节标题的机标<textarea id="t2v-machine-input" rows="10"></textarea></label><p id="t2v-machine-error" role="alert"></p><div class="buttons"><button id="cancel-t2v-machine">取消</button><button id="save-t2v-machine" class="btn yellow">保存机标</button></div>', () => {
   $('t2v-machine-input').focus();
   $('cancel-t2v-machine').onclick = hideDialog;
   $('save-t2v-machine').onclick = async () => {
    const button = $('save-t2v-machine');
    button.disabled = true;
    try {
     await api('set_tv2_machine', {task:owner.id, text:$('t2v-machine-input').value});
     hideDialog();
     await reload();
    } catch (error) {
     if ($('t2v-machine-error')) $('t2v-machine-error').textContent = error.message;
    } finally {
     button.disabled = false;
    }
   };
  });
 };
 $('t2v-video-file').onclick = () => {
  const owner = task();
  const target = owner.assets.find(asset => asset.role === 'target');
  if (!target) return;
  const importFile = target.ready ? window.R2VImport?.replaceAsset : window.R2VImport?.importAsset;
  importFile?.(owner.id, target.id);
 };
}

initT2VEditor();

/* 工作模式切换前要先把目标工作稿补齐，再切 docMode（见 t2v_workmode.js）。 */
window.ensureT2VWorkCopy = ensureWorkCopy;

/* ---------- §4.3 就地修正：映射选错了改列，不删任务、不重新粘贴 ---------- */
const REMAP_ORDER = ['sample_id', 'raw_id', 'target', 'v1_style', 'v1_summary',
  'v1_dynamic', 'v1_static', 'v2_tone', 'v2_scene', 'v2_subject', 'v2_element',
  'v2_summary', 'v2_instruction', 'quality_opinion'];

/* 本批不支持改 ID 取列：改 ID 会变更任务身份（task_key 串起工作稿、素材、任务库），
   做不到「改了就一致」，就不留这个「看似能改」的入口。 */
const REMAP_LOCKED = new Set(['sample_id', 'raw_id']);

function remapFieldLabel(key, item) {
  if (key === 'target') return '视频地址';
  if (key === 'sample_id') return '数据ID';
  if (key === 'raw_id') return '原始数据ID';
  if (key === 'quality_opinion') return '质检意见';
  return item.header || key;
}

function remapActionText(action) {
  return {update: '将写入', same: '不变', fill: '补空（原稿空白）',
    keep_filled: '已有值，保留', keep_manual: '人工改过，保留', error: '无法刷新'}[action] || action;
}

/* 对照只列会变化或需要解释的行，避免 14 行全铺开。
   目标视频例外：URL 没变也要显示「不变」，用户才敢确认这次不会重下素材。 */
function remapDiffRows(plan) {
  const changes = plan.changes || [];
  const rows = changes.filter(c => c.action !== 'same' || c.field === 'target');
  const effective = changes.some(c => c.action !== 'same');
  const head = effective ? '' : '<p class="remap-empty">这次修改不会改变任何字段。</p>';
  if (!rows.length) return head || '<p class="remap-empty">这次修改不会改变任何字段。</p>';
  return head + '<table class="remap-diff"><thead><tr><th>字段</th><th>列</th><th>结果</th></tr></thead><tbody>' +
    rows.map(c => '<tr><td>' + esc(c.label) + '</td><td>第' + c.old_column + '列 → 第' +
      c.new_column + '列</td><td>' + esc(remapActionText(c.action)) + '</td></tr>').join('') +
    '</tbody></table>';
}

/* 修正改了服务端的工作稿：本地「待保存 / 已确认」缓存必须一起作废，
   否则合并快照时旧值会盖掉新稿，页面上仍是原文。 */
function forgetSectionCache(id) {
  for (const key of [id, id + ':alternate']) {
    clearTimeout(sectionTimers.get(key));
    sectionTimers.delete(key);
    dirtySections.delete(key);
    dirtySectionRuns.delete(key);
    acknowledgedSections.delete(key);
    acknowledgedSectionRuns.delete(key);
    sectionErrors.delete(key);
  }
}

async function openRemapDialog() {
  const owner = task();
  if (!owner || !owner.provenance) return;
  // 对照必须基于真实工作稿：先把待保存的编辑落盘，否则「人工改过什么」判断的是旧值。
  try {
    await flushSections(owner.id);
  } catch (error) {
    note('当前工作稿保存失败，未打开修正：' + (error?.message || '请重试保存'));
    return;
  }
  if (task()?.id !== owner.id) return;
  // 本次修正锁定「用户正在看的那一份工作稿」。预览与应用都发这一份快照，
  // 不允许弹窗期间读到别的槽位——否则会出现「改的是主槽、看的是备用槽」。
  const slot = {mode: docMode, alternate: isAlternate(owner)};
  const slotName = (slot.alternate ? '备用槽' : '主槽') + '·' +
    (slot.mode === 'markc' ? '质检稿' : slot.mode === 'sections' ? '标注稿' : '工作稿');
  const record = owner.provenance.record || {};
  const width = Number(record.source_width) || 0;
  const fields = owner.provenance.fields || {};
  const keys = REMAP_ORDER.filter(key => fields[key] && !REMAP_LOCKED.has(key));
  if (!keys.length || !width) {
    showDialog('<h2>修正列映射</h2><p>本题没有可用的来源坐标，请重新粘贴这一行后再改映射。</p>' +
      '<div class="buttons"><button id="remap-close">返回</button></div>',
      () => $('remap-close').onclick = hideDialog);
    return;
  }
  const selects = keys.map(key => {
    const item = fields[key];
    const options = Array.from({length: width}, (_, i) =>
      '<option value="' + i + '"' + (i === item.column_index ? ' selected' : '') + '>第' +
      (i + 1) + '列</option>').join('');
    return '<label class="remap-row"><span class="remap-name">' + esc(remapFieldLabel(key, item)) +
      '</span><span class="remap-head">' + esc(item.header || '（无表头）') + '</span>' +
      '<select data-remap="' + key + '">' + options + '</select></label>';
  }).join('');
  showDialog('<h2>修正列映射</h2>' +
    '<p class="identity-hint">原任务第 ' + (record.row_number || '?') + ' 行，共 ' + width +
    ' 列。只按真正变化的列刷新；对照基于当前工作稿，人工改过的内容默认保留。</p>' +
    '<div class="remap-fields">' + selects + '</div>' +
    '<p class="identity-hint">本次只读取并修正 <b>' + esc(slotName) +
    '</b>；另一份工作稿、它的文字颜色与保存状态都不会被改动。</p>' +
    '<p class="identity-hint">数据ID / 原始数据ID 的取列位置本批不支持修改（会变更任务身份），' +
    '如需更正请重新粘贴这一行。</p>' +
    '<p class="identity-hint">对照说明：「将写入」是列变了、内容跟着换；「不变」是这次不碰它；' +
    '「补空」是列没变、但你的稿子是空的，顺手把来源值填进去。</p>' +
    '<label class="remap-opt"><input type="checkbox" id="remap-only-empty"> 只回填空值（已有内容一律不动）</label>' +
    '<label class="remap-opt"><input type="checkbox" id="remap-overwrite"> 覆盖人工修改（默认不覆盖）</label>' +
    '<div id="remap-diff"></div>' +
    '<div class="error-line" id="remap-error" role="alert"></div>' +
    '<div class="buttons"><button id="remap-cancel">取消</button>' +
    '<button class="btn" id="remap-preview">先看对照</button>' +
    '<button class="btn yellow" id="remap-apply">应用修改</button></div>', () => {
    $('remap-cancel').onclick = hideDialog;
    const payload = (dry) => ({
      task: owner.id,
      columns: Object.fromEntries([...document.querySelectorAll('#dialog [data-remap]')]
        .map(select => [select.dataset.remap, Number(select.value)])),
      // 槽位必须与页面当前可见稿一致，且预览/应用用同一份锁定快照。
      doc_mode: slot.mode,
      alternate: slot.alternate,
      // 不传 blocks：由「真正变了哪些列」在服务端推导，不提交全量块。
      only_empty: $('remap-only-empty').checked,
      overwrite_manual: $('remap-overwrite').checked,
      dry_run: dry,
    });
    const run = async (dry, button) => {
      $('remap-error').textContent = '';
      button.disabled = true;
      try {
        const result = JSON.parse((await api('t2v_remap', payload(dry))).message || '{}');
        if ((result.errors || []).length) {
          $('remap-error').textContent = result.errors.join('；');
        }
        if (dry) { $('remap-diff').innerHTML = remapDiffRows(result); return; }
        hideDialog();
        // 工作稿已在服务端改写：先作废本地缓存，再重绘，页面才会显示新稿。
        forgetSectionCache(owner.id);
        await reload();
        renderSections();
        const suffix = '（' + slotName + '）';
        note(result.wrote ? '已按新映射修正，' + slotName + '已同步更新。'
          : result.mapping_changed ? '列映射已更新，没有内容需要改写' + suffix + '。'
          : '没有字段需要写入，原结果保留' + suffix + '。');
      } catch (error) {
        $('remap-error').textContent = error.message || '修正失败，原结果已保留';
      } finally {
        button.disabled = false;
      }
    };
    $('remap-preview').onclick = () => run(true, $('remap-preview'));
    $('remap-apply').onclick = () => run(false, $('remap-apply'));
  });
}
