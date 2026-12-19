/* T2V rich text: Feishu Doc text palette, lossless runs and rich clipboard.
   The eight HEX values are Lark's own --ccmtoken-doc-textcolor-* tokens, so a
   color chosen here is byte-identical to the one in a Feishu document.

   v4.6.4: native browser ⌘C used to serialize the contenteditable DOM itself,
   which produced a pasteboard with a color-shifted RTF (#1F2329 -> #181A1F),
   a webarchive and hundreds of bytes of unrelated CSS. Feishu Sheets reads
   that as plain text and drops every inline color. We now intercept `copy`
   and write exactly two MIME flavors with Lark's own HTML shapes:
     - sheet: full <table> + per-cell data-sheet-value (default)
     - doc:   bare <meta charset> fragment (for Feishu Docs)
   The generator below is byte-compatible with intake/rich_text.py.

   v4.6.5: Feishu's standard font size is 10pt. The old table style pinned
   size 11, so pasted text looked one step larger than the surrounding cells.
   FONT_SIZE_PT is now the single source of truth and is written on the td
   and on every colored span (also in the flat Docs fragment).
*/
(function (root) {
 'use strict';
 const COLORS = {black:'#1F2329', gray:'#8F959E', red:'#D83931', orange:'#DE7802',
  yellow:'#DC9B04', green:'#2EA121', blue:'#245BDB', purple:'#6425D0'};
 const LABELS = {black:'默认黑', gray:'灰色', red:'红色', orange:'橙色',
  yellow:'黄色', green:'绿色', blue:'蓝色', purple:'紫色'};
 /* 飞书标准字号；剪贴板所有形态共用，禁止在别处硬编码。 */
 const FONT_SIZE_PT = 10;
 const FONT_SIZE_CSS = 'font-size:' + FONT_SIZE_PT + 'pt';
 function colorHex(color) {
  return COLORS[color] || (/^#[0-9a-f]{6}$/i.test(color) ? color.toUpperCase() : null);
 }
 const ranges = new Map();
 let activeArea = null;
 let activeColor = 'green';
 let changeHandler = null;
 let copyTarget = 'sheet';

 /* 成对符号快捷输入（规格 §7.3）。至少覆盖【】（）<>{}；
  * 无选区：插入成对符号，光标落在中间；
  * 有选区：用成对符号包裹选区，不替换正文；
  * 键盘与 IME 冲突：isComposing 时跳过，不拦截任何组合输入。 */
 const PAIRED_SYMBOLS = {
  '【': ['【', '】'],
  '（': ['（', '）'],
  '<': ['<', '>'],
  '{': ['{', '}'],
 };

 /* ---------- clipboard HTML builders (mirror intake/rich_text.py) ---------- */

 function escapeHtml(value) {
  return String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
 }
 function escapeAttr(value) {
  return escapeHtml(value).replace(/"/g, '&quot;').replace(/'/g, '&#x27;');
 }
 function rgb(hexColor) {
  return [1, 3, 5].map(index => parseInt(hexColor.slice(index, index + 2), 16));
 }
 function coloredSpan(run) {
  const value = colorHex(run.color) || COLORS.black;
  const [red, green, blue] = rgb(value);
  const text = escapeHtml(run.text).replace(/\n/g, '<br>');
  return '<span style="color:' + value + ';color:rgb(' + red + ', ' + green + ', ' + blue + ');' +
   FONT_SIZE_CSS + '"><font color="' + value + '">' + text + '</font></span>';
 }
 function sheetValue(runs) {
  return JSON.stringify(runs.map(run => {
   const value = colorHex(run.color) || COLORS.black;
   return {type:'text', text:run.text, fontColor:value,
    style:{fontColor:value, foreColor:value}};
  }));
 }
 /** Bare fragment for Feishu Docs: a <table> here would become a table block. */
 function buildDocumentHtml(runs) {
  return "<meta charset='utf-8'>" + runs.map(coloredSpan).join('');
 }
 /** Full table for Feishu Sheets / Excel: one cell, per-run rich text. */
 function buildSheetHtml(runs) {
  const td = '<td data-sheet-value="' + escapeAttr(sheetValue(runs)) + '"' +
   ' style="mso-data-placement:same-cell;white-space:pre-wrap;' +
   'font-family:Arial,sans-serif;' + FONT_SIZE_CSS + ';vertical-align:top">' +
   runs.map(coloredSpan).join('') + '</td>';
  return '<html><head><meta charset="utf-8"></head><body>' +
   '<table style="border-collapse:collapse"><tr>' + td + '</tr></table></body></html>';
 }
 function clipboardHtml(runs, target) {
  return target === 'doc' ? buildDocumentHtml(runs) : buildSheetHtml(runs);
 }

 /* ---------- target switch (one setting, used by ⌘C and both buttons) ---------- */

 function getCopyTarget() { return copyTarget; }
 function setCopyTarget(value) {
  copyTarget = value === 'doc' ? 'doc' : 'sheet';
  try { root.localStorage?.setItem('r2v-copy-target', copyTarget); } catch (error) { /* private mode */ }
  updateTargetButton();
 }
 function updateTargetButton() {
  const button = root.document?.getElementById('section-copy-target');
  if (!button) return;
  button.textContent = copyTarget === 'doc' ? '粘贴到：文档' : '粘贴到：表格';
  button.title = copyTarget === 'doc'
   ? '⌘C 与「复制」都生成飞书文档富文本片段（连续文字，10 号字，不插表格）'
   : '⌘C 与「复制」都生成飞书表格单元格富文本（10 号字 + 精确字色）';
  button.setAttribute('aria-pressed', String(copyTarget === 'sheet'));
 }
 try {
  copyTarget = root.localStorage?.getItem('r2v-copy-target') === 'doc' ? 'doc' : 'sheet';
 } catch (error) { /* private mode */ }

 /* ---------- editor ---------- */

 function areaOf(node) {
  const element = node?.nodeType === Node.ELEMENT_NODE ? node : node?.parentElement;
  return element?.closest?.('.sec-input[data-sec]') || null;
 }
 function remember(area) {
  if (!area) return;
  activeArea = area;
  activeColor = activeColor || area.dataset.activeColor || 'green';
  area.dataset.activeColor = activeColor;
  updateToolbar();
 }
 function saveSelection() {
  const selection = window.getSelection();
  const area = areaOf(selection?.anchorNode);
  if (area && selection.rangeCount && areaOf(selection.focusNode) === area) {
   ranges.set(area, selection.getRangeAt(0).cloneRange());
   remember(area);
  }
 }
 function restoreSelection(area) {
  area.focus({preventScroll:true});
  const saved = ranges.get(area);
  if (!saved) return;
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(saved);
 }
 function colorOf(element) {
  // cloneContents() detaches nodes, so getComputedStyle() would return the
  // default black there. The editor always writes color as an inline style.
  const value = element.style?.color ||
   (element.isConnected ? getComputedStyle(element).color : '');
  const match = value.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/);
  if (match) {
   const hex = '#' + match.slice(1, 4).map(part => Number(part).toString(16).padStart(2, '0')).join('').toUpperCase();
   return Object.keys(COLORS).find(name => COLORS[name] === hex) || hex;
  }
  return 'black';
 }
 /* 单一富文本遍历实现：文本、人工色 runs 与「纯文本偏移 → DOM 节点」映射同源产出。
    任何需要把纯文本偏移定位回编辑区的地方（如时间戳高亮）都必须走这里，
    不再各自用 innerText / textContent 另算一套换行规则（复核 P0-4）。*/
 function flattenFrom(nodes, area) {
  let text = '';
  let runs = [];
  const segments = [];  // {start, end, node, nodeStart, nodeEnd, virtual}
  function append(value, color, source) {
   if (!value) return;
   const start = text.length;
   text += value;
   const last = runs[runs.length - 1];
   if (last?.color === color) last.text += value;
   else runs.push({text:value, color});
   if (source) segments.push({start, end: text.length, ...source});
  }
  function visit(node, color) {
   if (node.nodeType === Node.TEXT_NODE) {
    append(node.nodeValue, color,
           {node, nodeStart: 0, nodeEnd: node.nodeValue.length, virtual: false});
    return;
   }
   if (node.nodeType !== Node.ELEMENT_NODE) return;
   const nextColor = node === area ? 'black' : colorOf(node);
   if (node.tagName === 'BR') {
    // <br> 贡献一个换行字符，但没有可定位的文本节点；标记 virtual。
    append('\n', nextColor, {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
    return;
   }
   // Chromium may turn an inserted newline into <div>…</div>. Once the
   // placeholder <br> is replaced by real text, the block boundary itself
   // is the newline; otherwise text from two visual lines would be joined.
   if ((node.tagName === 'DIV' || node.tagName === 'P') && text && !text.endsWith('\n')) {
    append('\n', nextColor, {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
    if (!node.textContent) return;
   }
   node.childNodes.forEach(child => visit(child, nextColor));
  }
  Array.from(nodes).forEach(node => visit(node, 'black'));
  if (!text) runs = [];
  return {text, runs, segments};
 }
 function flatten(area) { return flattenFrom(area.childNodes, area); }
 function readFrom(nodes, area) { return flattenFrom(nodes, area); }
 function read(area) { return readFrom(area.childNodes, area); }
 function appendRun(area, run) {
  const span = document.createElement('span');
  span.style.color = colorHex(run.color) || COLORS.black;
  span.dataset.sectionColor = colorHex(run.color) ? run.color : 'black';
  String(run.text || '').split('\n').forEach((part, index, parts) => {
   if (index) span.append(document.createElement('br'));
   if (part) span.append(document.createTextNode(part));
   if (!part && parts.length === 1) span.append(document.createTextNode(''));
  });
  area.append(span);
 }
 function write(area, text, runs) {
  ranges.delete(area);
  if (activeArea === area) activeArea = null;
  area.replaceChildren();
  (runs || []).forEach(run => appendRun(area, run));
  area.dataset.activeColor = area.dataset.activeColor || activeColor || 'green';
  area.setAttribute('aria-label', area.placeholder || '六栏富文本编辑');
 }
 function insertText(area, text) {
  // 有选区就替换，无选区才在光标处插入。必须以「当前真实选区」为准：
  // 工具栏/颜色操作导致焦点丢失时才回退到缓存 range（规格 §4.1）。
  const selection = window.getSelection();
  const liveRange = selection && selection.rangeCount &&
   areaOf(selection.anchorNode) === area && areaOf(selection.focusNode) === area
   ? selection.getRangeAt(0).cloneRange() : null;
  const range = liveRange || ranges.get(area);
  if (area !== document.activeElement) area.focus({preventScroll:true});
  if (range) {
   selection.removeAllRanges();
   selection.addRange(range);
  }
  document.execCommand('styleWithCSS', false, true);
  // execCommand('insertText') 替换当前选区并进入浏览器原生撤销栈，
  // 一次粘贴 / 替换只需一次撤销即可恢复。
  const inserted = document.execCommand('insertText', false, text);
  if (!inserted && range) {
   range.deleteContents();
   const node = document.createTextNode(text);
   range.insertNode(node);
   range.setStartAfter(node);
   range.collapse(true);
   selection.removeAllRanges();
   selection.addRange(range);
  }
  saveSelection();
  area.dispatchEvent(new Event('input', {bubbles:true}));
 }
 /* 成对符号包裹（规格 §7.3）：有选区把选区夹在中间（不替换正文），
    无选区插入一对空符号并让光标落在中间。一次操作进原生撤销栈。 */
 function wrapPaired(area, pair) {
  const selection = window.getSelection();
  const liveRange = selection && selection.rangeCount &&
   areaOf(selection.anchorNode) === area && areaOf(selection.focusNode) === area
   ? selection.getRangeAt(0).cloneRange() : ranges.get(area);
  if (area !== document.activeElement) area.focus({preventScroll:true});
  if (!liveRange) return;
  const hasSelection = !liveRange.collapsed && String(liveRange.toString()).length > 0;
  const selectedText = hasSelection ? liveRange.toString() : '';
  document.execCommand('styleWithCSS', false, true);
  // insertText 替换当前选区并进原生撤销栈：有选区=夹住原文，无选区=插入空符号对。
  document.execCommand('insertText', false, pair[0] + selectedText + pair[1]);
  if (!hasSelection) {
   // 无选区：把光标移到开符号之后（闭符号之前）。
   const after = window.getSelection();
   if (after?.rangeCount) {
    const r = after.getRangeAt(0);
    r.setStart(r.startContainer, r.startOffset - pair[1].length);
    r.collapse(true);
    after.removeAllRanges();
    after.addRange(r);
   }
  }
  saveSelection();
  area.dispatchEvent(new Event('input', {bubbles:true}));
 }
 function applyColor(area, color) {
  if (!colorHex(color)) return;
  activeColor = color;
  if (!area?.isConnected) { updateToolbar(); changeHandler?.(color, null); return; }
  remember(area);
  area.dataset.activeColor = color;
  restoreSelection(area);
  document.execCommand('styleWithCSS', false, true);
  document.execCommand('foreColor', false, colorHex(color));
  area.dispatchEvent(new Event('input', {bubbles:true}));
  saveSelection();
  updateToolbar();
  changeHandler?.(color, area);
 }

 /* ---------- §7.4 选中并移动一段文字 ---------- */
 /* 低冲突移动：右键"选中当前句/段"或"移动所选文字"→ 左键拖动带插入线 →
  * 松手移动（不复制、不重复）→ Esc 取消 → 一次撤销可恢复。
  * 原生 contenteditable 拖拽被统一接管（dragstart 拦截），不并行两套行为。 */
 let moveSession = null;   // {area, text, runs, guide, onMove, onUp, onKey}
 function selectSentence(area) {
  const selection = window.getSelection();
  if (area !== document.activeElement) area.focus({preventScroll:true});
  const flat = read(area);
  const caret = caretInArea(area, selection);
  if (caret == null) return;
  const text = flat.text;
  // 当前句边界：以 。！？\n 为分隔，包含句尾标点。
  const stops = '。！？!?;\n';
  let start = caret;
  while (start > 0 && !stops.includes(text[start - 1])) start -= 1;
  let end = caret;
  while (end < text.length && !stops.includes(text[end])) end += 1;
  if (end < text.length && stops.includes(text[end]) && text[end] !== '\n') end += 1;
  if (end <= start) return;
  selectOffsetRange(area, start, end);
 }

 /* 光标在 area 内的纯文本偏移；不在本编辑区返回 null。 */
 function caretInArea(area, selection) {
  if (!selection?.rangeCount) return null;
  const range = selection.getRangeAt(0);
  if (areaOf(range.startContainer) !== area) return null;
  const before = range.cloneRange();
  before.selectNodeContents(area);
  before.setEnd(range.startContainer, range.startOffset);
  return before.toString().length;
 }

 /* 按纯文本偏移在编辑区内选中 [start,end)。 */
 function selectOffsetRange(area, start, end) {
  const flat = read(area);
  const segAt = offset => {
   const seg = flat.segments.find(s => offset >= s.start && offset < s.end);
   if (seg) return {node: seg.node, offset: offset - seg.start};
   return {node: area, offset: offset};
  };
  const a = segAt(start), b = segAt(end);
  const selection = window.getSelection();
  const range = document.createRange();
  if (a.node.nodeType === Node.TEXT_NODE) range.setStart(a.node, a.offset);
  else range.setStart(area, Math.min(a.offset, area.childNodes.length));
  if (b.node.nodeType === Node.TEXT_NODE) range.setEnd(b.node, b.offset);
  else range.setEnd(area, Math.min(b.offset, area.childNodes.length));
  selection.removeAllRanges();
  selection.addRange(range);
  saveSelection();
 }

 /* 进入移动模式：记录待移动片段，挂全局拖动监听，显示插入线。 */
 function beginMove(area) {
  const selection = window.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return;
  const range = selection.getRangeAt(0);
  if (areaOf(range.startContainer) !== area) return;
  const moving = range.toString();
  if (!moving) return;
  cancelMove();
  const guide = document.createElement('div');
  guide.className = 'r2v-move-guide';
  area.style.position = area.style.position || 'relative';
  area.append(guide);
  moveSession = {area, moving, guide};
  root.addEventListener('pointermove', moveTrack);
  root.addEventListener('pointerup', moveCommit, {once:true});
  root.addEventListener('keydown', moveCancelKey, {capture:true});
  root.note?.('移动模式：拖动到目标位置后松手，按 Esc 取消');
 }
 function moveCancelKey(event) {
  if (event.key === 'Escape' && moveSession) {
   event.preventDefault();
   event.stopPropagation();
   cancelMove();
  }
 }
 function cancelMove() {
  if (!moveSession) return;
  const {guide} = moveSession;
  guide?.remove();
  root.removeEventListener('pointermove', moveTrack);
  root.removeEventListener('pointerup', moveCommit);
  root.removeEventListener('keydown', moveCancelKey, {capture:true});
  moveSession = null;
 }
 function moveTrack(event) {
  if (!moveSession) return;
  const {area, guide} = moveSession;
  if (areaOf(event.target) !== area) { guide.style.display = 'none'; return; }
  const rect = area.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right ||
      event.clientY < rect.top || event.clientY > rect.bottom) {
   guide.style.display = 'none'; return;
  }
  guide.style.display = 'block';
  guide.style.top = (event.clientY - rect.top) + 'px';
 }
 function moveCommit(event) {
  if (!moveSession) return;
  const {area, moving, guide} = moveSession;
  const rect = area.getBoundingClientRect();
  const inside = event.clientX >= rect.left && event.clientX <= rect.right &&
   event.clientY >= rect.top && event.clientY <= rect.bottom;
  guide.remove();
  root.removeEventListener('pointermove', moveTrack);
  root.removeEventListener('keydown', moveCancelKey, {capture:true});
  const flat = read(area);
  const text = flat.text;
  const target = inside ? caretInArea(area, window.getSelection()) : null;
  moveSession = null;
  if (target == null) return;
  const from = text.indexOf(moving);
  if (from < 0) return;
  const to = from + moving.length;
  // 落点落在被移动片段内部：原地不动，避免自我重叠。
  if (target >= from && target <= to) { saveSelection(); return; }
  const after = target > to ? target - moving.length : target;
  const nextText = text.slice(0, from) + text.slice(to) ;
  const inserted = nextText.slice(0, after) + moving + nextText.slice(after);
  const runs = flat.runs;
  // 以纯文本重写 runs（移动不改变人工色语义，按字符归属重切）：
  // 简化处理：移动后整段按原 runs 顺序重排会破坏色块边界，这里按字符级重切。
  const colorAt = offset => {
   let pos = 0;
   for (const run of runs) {
    if (offset < pos + run.text.length) return run.color;
    pos += run.text.length;
   }
   return 'black';
  };
  const nextRuns = [];
  for (let i = 0; i < inserted.length; ) {
   const color = colorAt(i);
   let j = i + 1;
   while (j < inserted.length && colorAt(j) === color) j += 1;
   nextRuns.push({text: inserted.slice(i, j), color});
   i = j;
  }
  write(area, inserted, nextRuns);
  area.dispatchEvent(new Event('input', {bubbles:true}));
  root.note?.('已移动所选文字；⌘Z 可撤销');
 }

let inputColorLocked = false;
/* 成对符号辅助的独立开关（不与其他校对功能绑定），设置持久化。 */
let pairsEnabled = true;
try {
 const stored = globalThis.localStorage?.getItem('r2v-pairs-enabled');
 if (stored === 'off') pairsEnabled = false;
} catch (_) {}

function setPairsEnabled(value) {
 pairsEnabled = !!value;
 try { globalThis.localStorage?.setItem('r2v-pairs-enabled', pairsEnabled ? 'on' : 'off'); } catch (_) {}
 return pairsEnabled;
}

/* 光标处字符读取：只在光标位于本编辑器且折叠时有效。 */
function caretChar(area, step) {
 const selection = window.getSelection();
 if (!selection?.rangeCount) return null;
 const range = selection.getRangeAt(0);
 if (!range.collapsed || areaOf(range.startContainer) !== area) return null;
 const offset = caretInArea(area, selection);
 if (offset == null) return null;
 const text = read(area).text;
 const at = offset + step;
 if (at < 0 || at >= text.length) return null;
 return {char: text[at], offset};
}

function bind(area) {
  area.addEventListener('beforeinput', event => {
   if (!inputColorLocked || event.isComposing || area.dataset.composing || !event.inputType?.startsWith('insert')) return;
   const selection = window.getSelection();
   if (!selection?.rangeCount || !selection.isCollapsed) return;
   document.execCommand('styleWithCSS', false, true);
   document.execCommand('foreColor', false, colorHex(activeColor));
  });
  area.dataset.activeColor = area.dataset.activeColor || activeColor;
  area.addEventListener('focus', () => remember(area));
  area.addEventListener('pointerup', saveSelection);
  area.addEventListener('keyup', saveSelection);
  /* §7.1 IME 组合输入：composition 期间不插色、不清选区、不干扰组合。
   * Chromium 把 composition 文本当普通 input 事件，但 selection 会随拼音变动；
   * 记录 composing 标志，Enter 提交时跳过 foreColor 重着色（会丢拼音候选）。 */
  area.addEventListener('compositionstart', () => { area.dataset.composing = '1'; });
  area.addEventListener('compositionend', () => {
   delete area.dataset.composing;
   saveSelection();
  });
  area.addEventListener('paste', event => {
   event.preventDefault();
   // 关键顺序：saveSelection 必须在任何 execCommand 之前，且插入前不得执行
   // foreColor（它会折叠选区并把光标末尾写回缓存，导致「我好」→「我好你好」）。
   // 粘贴文字继承当前选区处的颜色，不改色、不清空选区、不破坏颜色复制状态。
   saveSelection();
   remember(area);
   area.dataset.activeColor = activeColor;
   insertText(area, event.clipboardData?.getData('text/plain') || '');
  });
  area.addEventListener('drop', event => {
   event.preventDefault();
   remember(area);
   insertText(area, event.dataTransfer?.getData('text/plain') || '');
  });
  area.addEventListener('keydown', event => {
   // §7.1 IME 组合期间不插 Enter、不动 foreColor，防丢拼音候选。
   if (event.key !== 'Enter' || event.ctrlKey || event.metaKey || event.altKey ||
       event.shiftKey || event.isComposing || area.dataset.composing) return;
   event.preventDefault();
   saveSelection();
   insertText(area, '\n');
   // WebKit/Chromium can drop the pending typing color when Enter creates
   // a new block. Reapply it at the new caret before the next character.
   document.execCommand('styleWithCSS', false, true);
   document.execCommand('foreColor', false, colorHex(activeColor));
   saveSelection();
  });
  /* §7.2 Esc 退出连续飘色：恢复默认色，当前色指示立即更新。
   * 色板 Esc 关面板；编辑器 Esc 退出连续飘色——两者职责不同。 */
  area.addEventListener('keydown', event => {
   if (event.key !== 'Escape' || event.isComposing || area.dataset.composing) return;
   if (activeColor === 'black') return;
   activeColor = 'black';
   area.dataset.activeColor = 'black';
   updateToolbar();
   root.note?.('已退出连续飘色，恢复默认黑');
  });
  // 成对符号快捷键（规格 §7.3）：无选区插入成对符号（光标居中），有选区包裹选区。
  area.addEventListener('keydown', event => {
   if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
   const pair = PAIRED_SYMBOLS[event.key];
   if (!pair) {
    // 右符号跳过：光标后紧邻同一个闭符号时，键入闭符号只后移一格，不重复插入。
    if (!pairsEnabled) return;
    const closing = Object.values(PAIRED_SYMBOLS).some(item => item[1] === event.key);
    if (!closing) return;
    const ahead = caretChar(area, 0);
    if (!ahead || ahead.char !== event.key) return;
    event.preventDefault();
    selectOffsetRange(area, ahead.offset + 1, ahead.offset + 1);
    return;
   }
   if (!pairsEnabled) return;
   event.preventDefault();
   saveSelection();
   wrapPaired(area, pair);
  });
  // 空对退格：光标正好在两个成对符号之间时，一次 Backspace 删掉整对。
  area.addEventListener('keydown', event => {
   if (event.key !== 'Backspace' || event.isComposing || !pairsEnabled) return;
   if (event.ctrlKey || event.metaKey || event.altKey) return;
   const selection = window.getSelection();
   if (!selection?.rangeCount || !selection.isCollapsed) return;
   const before = caretChar(area, -1);
   const after = caretChar(area, 0);
   if (!before || !after) return;
   if (!PAIRED_SYMBOLS[before.char] || PAIRED_SYMBOLS[before.char][1] !== after.char) return;
   event.preventDefault();
   // caretChar 的 offset 是光标位置，不是字符下标：开符号在下标 offset-1。
   selectOffsetRange(area, before.offset - 1, after.offset + 1);
   // execCommand('delete') 进原生撤销栈；某些 WebView 会返回 false，直接删选区兜底。
   let removed = false;
   try { removed = document.execCommand('delete'); } catch (_) { removed = false; }
   if (!removed) {
    const live = window.getSelection();
    if (live?.rangeCount) live.getRangeAt(0).deleteContents();
   }
   area.dispatchEvent(new Event('input', {bubbles:true}));
   saveSelection();
  });
  // §7.4 选中并移动文字：右键菜单提供"选中当前句/段"与"移动所选文字"。
  // 拦截原生拖拽：统一由 beginMove 接管，避免浏览器默认拖放与自定义移动并行。
  area.addEventListener('dragstart', event => { event.preventDefault(); });
  area.addEventListener('contextmenu', event => {
   remember(area);
   const selection = window.getSelection();
   const hasSelection = selection?.rangeCount && !selection.isCollapsed &&
    areaOf(selection.anchorNode) === area;
   const items = [['选中当前句', () => selectSentence(area)]];
   if (hasSelection) {
    items.push(['移动所选文字', () => beginMove(area)]);
   }
   event.preventDefault();
   root.R2VSectionContextMenu?.(event, items);
  });
 }

 /* Take over ⌘C inside the six editors. Synchronous setData is mandatory:
    an async round-trip to the Python backend cannot beat the user's ⌘V. */
 root.document?.addEventListener?.('copy', event => {
  const selection = window.getSelection();
  if (!event.clipboardData || !selection?.rangeCount || selection.isCollapsed) return;
  const area = areaOf(selection.anchorNode);
  if (!area || areaOf(selection.focusNode) !== area) return;
  const fragment = selection.getRangeAt(0).cloneContents();
  const result = readFrom(fragment.childNodes, area);
  if (!result.text) return;
  event.preventDefault();
  event.clipboardData.setData('text/html', clipboardHtml(result.runs, copyTarget));
  event.clipboardData.setData('text/plain', result.text);
 }, true);

 function updateToolbar() {
  const host = document.getElementById('section-color-tools');
  if (!host) return;
  host.querySelectorAll('[data-color]').forEach(button => {
   const selected = button.dataset.color === activeColor;
   button.setAttribute('aria-pressed', String(selected));
   button.title = (LABELS[button.dataset.color] || button.dataset.color) + (selected ? ' · 当前颜色' : ' · 点击切换');
  });
  const toggle = document.getElementById('section-color-toggle');
  if (toggle) toggle.style.setProperty('--active-ink', colorHex(activeColor));
  updateTargetButton();
 }
 function bindToolbar(handler) {
  changeHandler = handler;
  const host = document.getElementById('section-color-tools');
  if (!host) return;
  if (!document.getElementById('section-color-lock')) {
   const lock = document.createElement('button');lock.id='section-color-lock';lock.type='button';lock.textContent='锁定输入色';lock.setAttribute('aria-pressed','false');
   lock.onmousedown=event=>event.preventDefault();lock.onclick=()=>{inputColorLocked=!inputColorLocked;lock.setAttribute('aria-pressed',String(inputColorLocked));lock.textContent=inputColorLocked?'已锁定输入色':'锁定输入色';};
   host.prepend(lock);
  }
  const toggle = document.getElementById('section-color-toggle');
  const palette = document.getElementById('section-color-palette');
  const targetButton = document.getElementById('section-copy-target');
  if (targetButton) {
   targetButton.onclick = () => setCopyTarget(copyTarget === 'doc' ? 'sheet' : 'doc');
   updateTargetButton();
  }
  const swatches = [
   // 飞书文档「文字颜色」原生 8 色，排在色板最前，保证所见即所粘。
   '#1F2329','#8F959E','#D83931','#DE7802','#DC9B04','#2EA121','#245BDB','#6425D0',
   '#000000','#434343','#666666','#999999','#B7B7B7','#CCCCCC','#D9D9D9','#EFEFEF','#F3F3F3','#FFFFFF',
   '#980000','#FF0000','#FF9900','#FFFF00','#00FF00','#00FFFF','#4A86E8','#0000FF','#9900FF','#FF00FF',
   '#E6B8AF','#F4CCCC','#FCE5CD','#FFF2CC','#D9EAD3','#D0E0E3','#C9DAF8','#CFE2F3','#D9D2E9','#EAD1DC',
   '#DD7E6B','#EA9999','#F9CB9C','#FFE599','#B6D7A8','#A2C4C9','#A4C2F4','#9FC5E8','#B4A7D6','#D5A6BD',
   '#CC4125','#E06666','#F6B26B','#FFD966','#93C47D','#76A5AF','#6D9EEB','#6FA8DC','#8E7CC3','#C27BA0',
   '#A61C00','#CC0000','#E69138','#F1C232','#6AA84F','#45818E','#3C78D8','#3D85C6','#674EA7','#A64D79',
   '#85200C','#990000','#B45F06','#BF9000','#38761D','#134F5C','#1155CC','#0B5394','#351C75','#741B47',
   '#5B0F00','#660000','#783F04','#7F6000','#274E13','#0C343D','#1C4587','#073763','#20124D','#4C1130'
  ];
  function close() { palette.hidden = true; toggle.setAttribute('aria-expanded', 'false'); }
  toggle.onmousedown = event => event.preventDefault();
  toggle.onclick = () => {
   saveSelection();
   palette.hidden = !palette.hidden;
   toggle.setAttribute('aria-expanded', String(!palette.hidden));
  };
  function use(color) {
   if (activeArea?.offsetWidth) applyColor(activeArea, color);
   else applyColor(null, color);
   close();
  }
  const grid = document.getElementById('section-color-grid');
  for (const color of swatches) {
   const button = document.createElement('button');
   button.type = 'button';
   button.dataset.color = color;
   button.setAttribute('aria-label', color);
   button.style.setProperty('--annotation-color', color);
   grid.append(button);
  }
  host.querySelectorAll('[data-color]').forEach(button => {
   button.addEventListener('mousedown', event => event.preventDefault());
   button.addEventListener('click', () => use(button.dataset.color));
  });
  document.getElementById('section-color-custom').onsubmit = event => {
   event.preventDefault();
   const input = event.currentTarget.elements.hex;
   use('#' + input.value.replace(/^#/, '').toUpperCase());
  };
  // 成对符号工具栏按钮（规格 §7.3）：点击插入或包裹选区，与键盘方式同一条路径。
  const pairedHost = document.getElementById('section-paired-tools');
  if (pairedHost) {
   pairedHost.querySelectorAll('[data-paired]').forEach(button => {
    const pair = button.dataset.paired;
    button.addEventListener('mousedown', event => event.preventDefault());
    button.addEventListener('click', () => {
     const area = activeArea?.isConnected ? activeArea
      : document.querySelector('#sections-doc .sec-input[data-sec]');
     if (!area) return;
     remember(area);
     area.focus({preventScroll:true});
     wrapPaired(area, [pair[0], pair[pair.length - 1]]);
    });
   });
  }
  document.addEventListener('pointerdown', event => { if (!host.contains(event.target)) close(); });
  host.addEventListener('keydown', event => { if (event.key === 'Escape') close(); });
  updateToolbar();
 }
 root.document?.addEventListener?.('selectionchange', saveSelection);
root.R2VRichText = {COLORS, LABELS, FONT_SIZE_PT, colorHex, read, flatten, flattenFrom, write, bind,
 bindToolbar, applyColor, buildDocumentHtml, buildSheetHtml, clipboardHtml,
 sheetValue, coloredSpan, getCopyTarget, setCopyTarget, wrapPaired, PAIRED_SYMBOLS,
 setPairsEnabled,
 get pairsEnabled() { return pairsEnabled; },
 get activeColor() { return activeColor; }};
})(typeof globalThis !== 'undefined' ? globalThis : this);
