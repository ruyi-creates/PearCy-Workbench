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
  '(': ['(', ')'],
  '《': ['《', '》'],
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
 const NAMED_COLORS = {
  black: 'black', gray: 'gray', grey: 'gray', red: 'red', orange: 'orange',
  yellow: 'yellow', green: 'green', blue: 'blue', purple: 'purple',
  maroon: '#800000', darkred: '#8B0000', crimson: '#DC143C',
  darkgreen: '#006400', navy: '#000080', teal: '#008080',
  magenta: '#FF00FF', cyan: '#00FFFF', white: '#FFFFFF',
 };
 function parseColorValue(raw) {
  if (!raw || typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed || /^(inherit|initial|unset|currentcolor|transparent)$/i.test(trimmed)) return null;
  const named = NAMED_COLORS[trimmed.toLowerCase()];
  if (named) return named;
  if (/^#[0-9a-f]{3}$/i.test(trimmed)) {
   const hex = ('#' + trimmed[1] + trimmed[1] + trimmed[2] + trimmed[2] + trimmed[3] + trimmed[3]).toUpperCase();
   return Object.keys(COLORS).find(name => COLORS[name] === hex) || hex;
  }
  if (/^#[0-9a-f]{6}([0-9a-f]{2})?$/i.test(trimmed)) {
   const hex = trimmed.slice(0, 7).toUpperCase();
   return Object.keys(COLORS).find(name => COLORS[name] === hex) || hex;
  }
  const match = trimmed.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)(?:[,\s/]+([\d.]+))?/i);
  if (match) {
   if (match[4] !== undefined && Number(match[4]) === 0) return null;
   const hex = '#' + match.slice(1, 4).map(part => Math.max(0, Math.min(255, Number(part))).toString(16).padStart(2, '0')).join('').toUpperCase();
   return Object.keys(COLORS).find(name => COLORS[name] === hex) || hex;
  }
  return null;
 }
 function explicitColorOf(element) {
  if (!element || element.nodeType !== Node.ELEMENT_NODE) return null;
  // Always read inline style.color FIRST: execCommand('foreColor') mutates
  // style.color in-place while leaving an older data-section-color attribute
  // on the same <span>.
  const fromInline = parseColorValue(element.style?.color || '');
  if (fromInline) return fromInline;
  const fontAttr = element.tagName === 'FONT' ? parseColorValue(element.getAttribute?.('color') || '') : null;
  if (fontAttr) return fontAttr;
  const tagged = element.dataset?.sectionColor;
  if (tagged && colorHex(tagged)) return tagged;
  return null;
 }
 function colorOf(element, inherited = null) {
  const explicit = explicitColorOf(element);
  if (explicit) return explicit;
  if (inherited) return inherited;
  const dark = root.document?.documentElement?.dataset?.theme === 'dark';
  if (!dark && element?.isConnected && typeof getComputedStyle === 'function') {
   const fromComputed = parseColorValue(getComputedStyle(element).color);
   if (fromComputed) return fromComputed;
  }
  return 'black';
 }
 function ancestorColorOf(node, area) {
  let cur = node?.nodeType === Node.ELEMENT_NODE ? node : node?.parentElement;
  while (cur && cur !== area) {
   const found = explicitColorOf(cur);
   if (found) return found;
   cur = cur.parentElement;
  }
  return 'black';
 }
 /* 单一富文本遍历实现：文本、人工色 runs 与「纯文本偏移 → DOM 节点」映射同源产出。
    任何需要把纯文本偏移定位回编辑区的地方（如时间戳高亮）都必须走这里，
    不再各自用 innerText / textContent 另算一套换行规则（复核 P0-4）。*/
 const CLIPBOARD_BLOCK_TAGS = new Set([
  'DIV', 'P', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'LI',
  'BLOCKQUOTE', 'PRE', 'SECTION', 'ARTICLE', 'HEADER', 'FOOTER', 'HR', 'TR',
 ]);
 const CLIPBOARD_CONTAINER_TAGS = new Set([
  'BODY', 'HTML', 'UL', 'OL', 'TABLE', 'THEAD', 'TBODY', 'TFOOT', 'SECTION', 'ARTICLE', 'MAIN', 'HEADER', 'FOOTER',
 ]);
 function flattenFrom(nodes, area, initialColor = 'black', options = {}) {
  const clipboardMode = !!options?.clipboard;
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
  function hasVisibleText(el) {
   return Boolean(String(el?.textContent || '').replace(/\u00a0/g, ' ').trim());
  }
  function visit(node, color) {
   if (node.nodeType === Node.TEXT_NODE) {
    let val = String(node.nodeValue || '').replace(/\r\n?/g, '\n');
    if (clipboardMode && !val.trim()) {
     const parentTag = node.parentNode?.tagName;
     if (CLIPBOARD_CONTAINER_TAGS.has(parentTag) ||
         (parentTag === 'TR') ||
         (val.includes('\n') && (CLIPBOARD_BLOCK_TAGS.has(node.previousSibling?.tagName) || CLIPBOARD_BLOCK_TAGS.has(node.nextSibling?.tagName)))) {
      return;
     }
    }
    append(val, color,
           {node, nodeStart: 0, nodeEnd: val.length, virtual: false});
    return;
   }
   if (node.nodeType !== Node.ELEMENT_NODE) return;
   const tag = node.tagName;
   if (clipboardMode && (tag === 'STYLE' || tag === 'SCRIPT' || tag === 'META' || tag === 'LINK' || tag === 'HEAD' || tag === 'TITLE')) return;
   const nextColor = node === area ? 'black' : (explicitColorOf(node) || color);
   if (tag === 'BR') {
    // WebKit appends a direct trailing BR as a caret placeholder when the
    // editor ends in an inserted inline fragment. Authored trailing breaks
    // have their own rich-text span or precede that placeholder.
    if (area?.isContentEditable && node.parentNode === area && !node.nextSibling) return;
    // <br> 贡献一个换行字符，但没有可定位的文本节点；标记 virtual。
    append('\n', nextColor, {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
    return;
   }
   if (clipboardMode) {
    if (tag === 'HR') {
     if (text && !text.endsWith('\n')) append('\n', nextColor, {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
     return;
    }
    if (CLIPBOARD_BLOCK_TAGS.has(tag)) {
     const isEmptyBlock = !hasVisibleText(node);
     const hasNestedBlock = Array.from(node.children || []).some(c => CLIPBOARD_BLOCK_TAGS.has(c.tagName) || CLIPBOARD_CONTAINER_TAGS.has(c.tagName));
     if (!hasNestedBlock) {
      if (text && !text.endsWith('\n')) {
       append('\n', nextColor, {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
      }
      if (isEmptyBlock) {
       // Explicit blank line (<p><br></p>, <div><br></div>, <p>&nbsp;</p>): preserve the blank line '\n'.
       if (text && (node.querySelector?.('br') || (node.textContent || '').includes('\u00a0') || tag === 'P')) {
        append('\n', nextColor, {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
       }
       return;
      }
      if (tag === 'TR') {
       const cells = Array.from(node.children || []).filter(c => c.tagName === 'TD' || c.tagName === 'TH');
       cells.forEach((cell, idx) => {
        if (idx > 0) append('\t', nextColor, {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
        visit(cell, nextColor);
       });
       return;
      }
      const kids = Array.from(node.childNodes || []);
      kids.forEach((child, idx) => {
       // Skip a single trailing placeholder <br> inside a non-empty paragraph (<p>text<br></p>).
       if (idx === kids.length - 1 && child.nodeType === Node.ELEMENT_NODE && child.tagName === 'BR') return;
       visit(child, nextColor);
      });
      return;
     }
    }
    node.childNodes.forEach(child => visit(child, nextColor));
    return;
   }
   // Chromium may turn an inserted newline into <div>…</div>. Once the
   // placeholder <br> is replaced by real text, the block boundary itself
   // is the newline; otherwise text from two visual lines would be joined.
   if ((tag === 'DIV' || tag === 'P') && text && !text.endsWith('\n')) {
    append('\n', nextColor, {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
    if (!node.textContent) return;
   }
   node.childNodes.forEach(child => visit(child, nextColor));
  }
  Array.from(nodes).forEach(node => visit(node, initialColor || 'black'));
  if (!text) runs = [];
  return {text, runs, segments};
 }
 const flatCache = new WeakMap();
 function invalidateFlat(area) {
  if (!area) return;
  flatCache.delete(area);
  if (area.dataset) area.dataset.flatVer = String((Number(area.dataset.flatVer) || 0) + 1);
 }
 function flatten(area) {
  if (!area) return {text:'', runs:[], segments:[]};
  const ver = area.dataset?.flatVer || '0';
  const cached = flatCache.get(area);
  if (cached && cached.ver === ver && cached.childCount === area.childNodes.length) return cached.data;
  const data = flattenFrom(area.childNodes, area);
  flatCache.set(area, {ver, childCount: area.childNodes.length, data});
  return data;
 }
 function readFrom(nodes, area, initialColor = 'black', options = {}) { return flattenFrom(nodes, area, initialColor, options); }
 function read(area) { return flatten(area); }
 function appendRun(area, run) {
  const span = document.createElement('span');
  span.style.color = colorHex(run.color) || COLORS.black;
  span.dataset.sectionColor = colorHex(run.color) ? run.color : 'black';
  String(run.text || '').replace(/\r\n?/g, '\n').split('\n').forEach((part, index, parts) => {
   if (index) span.append(document.createElement('br'));
   if (part) span.append(document.createTextNode(part));
   if (!part && parts.length === 1) span.append(document.createTextNode(''));
  });
  area.append(span);
 }
 /* Emit <br> as top-level siblings outside <span> so macOS WKWebView's
    execCommand('insertHTML') never collapses trailing <br> inside inline spans. */
 function runsToEditableHtml(runs) {
  const parts = [];
  let endsWithBreak = false;
  for (const run of runs || []) {
   const hex = colorHex(run.color) || COLORS.black;
   const tag = colorHex(run.color) ? run.color : 'black';
   const lines = String(run.text || '').replace(/\r\n?/g, '\n').split('\n');
   lines.forEach((line, index) => {
    if (index > 0) {
     parts.push('<br>');
     endsWithBreak = true;
    }
    if (line) {
     parts.push('<span style="color:' + hex + '" data-section-color="' + escapeAttr(tag) + '">' + escapeHtml(line) + '</span>');
     endsWithBreak = false;
    }
   });
  }
  if (endsWithBreak) {
   // Wrap the very last trailing break in a span so flattenFrom does not treat it as WebKit's caret placeholder.
   parts.pop();
   parts.push('<span data-section-color="black"><br></span>');
  }
  return parts.join('');
 }
 function write(area, text, runs) {
  ranges.delete(area);
  if (activeArea === area && root.document?.activeElement !== area) activeArea = null;
  area.replaceChildren();
  (runs || []).forEach(run => appendRun(area, run));
  invalidateFlat(area);
  area.dataset.activeColor = area.dataset.activeColor || activeColor || 'green';
  area.setAttribute('aria-label', area.placeholder || '六栏富文本编辑');
 }
 function execWithSingleInput(area, fn) {
  let fired = false;
  const mark = () => { fired = true; invalidateFlat(area); };
  const canRemove = typeof area.removeEventListener === 'function';
  if (canRemove) area.addEventListener?.('input', mark, true);
  let result = false;
  try {
   result = fn();
  } finally {
   if (canRemove) area.removeEventListener('input', mark, true);
   invalidateFlat(area);
  }
  saveSelection();
  if (!fired) area.dispatchEvent(new Event('input', {bubbles:true}));
  return result;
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
  execWithSingleInput(area, () => {
   document.execCommand('styleWithCSS', false, true);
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
   return inserted;
  });
 }
 function resolveTargetEditor() {
  const isVisible = el => Boolean(el?.isConnected && el.isContentEditable &&
   (typeof el.getClientRects !== 'function' || el.getClientRects().length > 0));
  const sel = root.window?.getSelection?.() || (typeof window !== 'undefined' ? window.getSelection?.() : null);
  const fromSel = areaOf(sel?.anchorNode);
  if (isVisible(fromSel)) return fromSel;
  if (isVisible(activeArea)) return activeArea;
  const candidates = [...(root.document?.querySelectorAll?.('#quality-page, #sections-doc .sec-input[data-sec]') || [])];
  return candidates.find(isVisible) || null;
 }
 function alignRunsToPlainText(runs, plainText) {
  if (!runs?.length || !plainText || typeof plainText !== 'string') return runs;
  const normPlain = plainText.replace(/\r\n?/g, '\n');
  if (!normPlain.includes('\n')) return runs;
  const normRuns = runs.map(r => ({text: String(r.text || '').replace(/\r\n?/g, '\n'), color: r.color || 'black'}));
  const htmlNonWs = normRuns.map(r => r.text).join('').replace(/\s+/g, '');
  const plainNonWs = normPlain.replace(/\s+/g, '');
  if (!htmlNonWs || htmlNonWs !== plainNonWs) return normRuns;
  // Project exact per-visible-character colors onto authoritative text/plain newlines & spacing.
  const colors = [];
  for (const run of normRuns) {
   for (const ch of run.text) {
    if (!/\s/.test(ch)) colors.push(run.color);
   }
  }
  const projected = [];
  let ci = 0;
  let lastColor = colors[0] || 'black';
  for (const ch of normPlain) {
   const isWs = /\s/.test(ch);
   const color = isWs ? (ch === '\n' ? lastColor : (colors[ci] || lastColor)) : (colors[ci++] || 'black');
   if (!isWs) lastColor = color;
   const prev = projected[projected.length - 1];
   if (prev && prev.color === color) prev.text += ch;
   else projected.push({text: ch, color});
  }
  return projected;
 }
 function extractSheetCellRuns(rawAttr) {
  const parsed = JSON.parse(rawAttr || '[]');
  const items = Array.isArray(parsed) ? parsed
   : (Array.isArray(parsed?.richText) ? parsed.richText
   : (Array.isArray(parsed?.value) ? parsed.value
   : (Array.isArray(parsed?.values) ? parsed.values
   : (Array.isArray(parsed?.segments) ? parsed.segments : null))));
  if (!items || !items.length) return null;
  const runs = [];
  for (const item of items) {
   let txt = '';
   if (item?.type === 'lineBreak' || item?.type === 'br') txt = '\n';
   else if (typeof item?.text === 'string') txt = item.text;
   else if (typeof item?.value === 'string') txt = item.value;
   if (!txt) continue;
   txt = txt.replace(/\r\n?/g, '\n');
   const rawColor = item.fontColor || item.foreColor || item.color ||
    item.style?.fontColor || item.style?.foreColor || item.style?.color ||
    item.segmentStyle?.foreColor || item.segmentStyle?.fontColor || '';
   const color = parseColorValue(rawColor) || 'black';
   const last = runs[runs.length - 1];
   if (last && last.color === color) last.text += txt;
   else runs.push({text: txt, color});
  }
  return runs.length ? runs : null;
 }
 function parseClipboardRuns(html, plainText = '') {
  if (!html || typeof html !== 'string') return null;
  try {
   const dom = new DOMParser().parseFromString(html, 'text/html');
   const sheetCells = [...dom.querySelectorAll('td[data-sheet-value]')];
   if (sheetCells.length) {
    const combined = [];
    const pushRun = (text, color = 'black') => {
     if (!text) return;
     const last = combined[combined.length - 1];
     if (last && last.color === color) last.text += text;
     else combined.push({text, color});
    };
    let lastRow = null;
    for (const cell of sheetCells) {
     const cellRuns = extractSheetCellRuns(cell.getAttribute('data-sheet-value'));
     if (!cellRuns) continue;
     const row = cell.closest?.('tr') || null;
     if (combined.length) pushRun(row && lastRow && row !== lastRow ? '\n' : '\t', 'black');
     for (const r of cellRuns) pushRun(r.text, r.color);
     lastRow = row;
    }
    if (combined.length) return alignRunsToPlainText(combined, plainText);
   }
   if (/(?:color\s*=|color\s*:|data-section-color)/i.test(html)) {
    // Normalize <font color="..."> into inline style so readFrom captures exact color.
    for (const font of dom.body.querySelectorAll('font[color]')) {
     const c = font.getAttribute('color') || '';
     if (parseColorValue(c) && !font.style.color) font.style.color = c.trim();
    }
    const flat = readFrom(dom.body.childNodes, dom.body, 'black', {clipboard: true});
    if (flat.runs.length && flat.runs.some(r => r.color && r.color !== 'black')) {
     return alignRunsToPlainText(flat.runs, plainText);
    }
   }
  } catch (_) {}
  return null;
 }
 function insertRuns(area, runs) {
  if (!runs?.length) return;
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
  const html = runsToEditableHtml(runs);
  const ok = execWithSingleInput(area, () => {
   document.execCommand('styleWithCSS', false, true);
   let res = false;
   try { res = document.execCommand('insertHTML', false, html); } catch (_) { res = false; }
   if (!res && range) {
    range.deleteContents();
    const box = document.createElement('div');
    box.innerHTML = html;
    const frag = document.createDocumentFragment();
    let lastNode = null;
    while (box.firstChild) { lastNode = box.firstChild; frag.append(lastNode); }
    range.insertNode(frag);
    if (lastNode) { range.setStartAfter(lastNode); range.collapse(true); }
    selection.removeAllRanges();
    selection.addRange(range);
    res = true;
   }
   syncColorAttributes(area);
   return res;
  });
  if (!ok) insertText(area, runs.map(r => r.text).join(''));
 }
 /* Keep the selected color runs in one native undo transaction. */
 function wrapPaired(area, pair) {
  const selection = window.getSelection();
  const range = selection?.rangeCount &&
   areaOf(selection.anchorNode) === area && areaOf(selection.focusNode) === area
   ? selection.getRangeAt(0).cloneRange() : ranges.get(area);
  if (!range) return;
  let start=manuscriptOffset(area,range,false),end=manuscriptOffset(area,range,true);
  const flat=read(area), text=flat.text;
  const pairs=['【】','（）','<>','{}','《》','()','「」','“”'];
  let outer='';
  if(end-start>=2&&pairs.includes(text[start]+text[end-1])){
   outer=text[start]+text[end-1];start++;end--;
  }else if(start>0&&end<text.length&&pairs.includes(text[start-1]+text[end])){
   outer=text[start-1]+text[end];
   selectOffsetRange(area,start-1,end+1);
  }
  const color=area.dataset.activeColor||activeColor;
  const runs=sliceRuns(flat.runs,start,end);
  const remove=outer===pair.join('');
  if(!remove){runs.unshift({text:pair[0],color});runs.push({text:pair[1],color});}
  const offset=start-(outer?1:0)+(remove?0:1);
  const selected=outer?selection.getRangeAt(0).cloneRange():range;
  if(replaceRuns(area,selected,runs))selectOffsetRange(area,offset,offset+end-start);
 }
 function syncColorAttributes(area) {
  if (!area?.querySelectorAll) return;
  for (const node of area.querySelectorAll('[data-section-color], span[style*="color"], font[color]')) {
   if (node.tagName === 'FONT' && node.getAttribute('color') && !node.style.color) {
    node.style.color = node.getAttribute('color');
   }
   if (node.style?.color) {
    const resolved = colorOf(node);
    if (resolved) node.dataset.sectionColor = resolved;
   }
  }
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
  syncColorAttributes(area);
  invalidateFlat(area);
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
   const seg = flat.segments.find(s => s.node && offset >= s.start && offset <= s.end);
   if (seg) return {node: seg.node, offset: seg.nodeStart + offset - seg.start};
   const after = flat.segments.find(s => s.node && s.start >= offset);
   return after ? {node:after.node, offset:after.nodeStart} : {node:area, offset:area.childNodes.length};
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

 function protectedText(text, includeSquare = true) {
  const pairs = includeSquare ? {'【':'】', '{':'}', '《':'》'} : {'{':'}', '《':'》'};
  const re = includeSquare ? /[【】{}《》]/g : /[{}《》]/g;
  const protectedRanges = [];
  const stack = [];
  let ambiguous = false;
  for (const match of text.matchAll(re)) {
   const symbol = match[0];
   if (pairs[symbol]) stack.push({start:match.index, close:pairs[symbol]});
   else if (stack.at(-1)?.close === symbol) {
    protectedRanges.push([stack.pop().start, match.index + 1]);
   } else {
    ambiguous = true;
   }
  }
  // Cap unclosed brackets to the end of their own line so one unclosed bracket never disables completion for the entire manuscript.
  for (const open of stack) {
   const lineEnd = text.indexOf('\n', open.start);
   protectedRanges.push([open.start, lineEnd < 0 ? text.length + 1 : lineEnd]);
  }
  return {contains:offset => protectedRanges.some(([a, b]) => offset >= a && offset < b),
   ambiguous:ambiguous || stack.length > 0};
 }

 function toHalfwidthDigits(value) {
  return String(value || '').replace(/[０-９]/g, ch => String.fromCharCode(ch.charCodeAt(0) - 0xFEE0));
 }

 function tokenEdits(text, scope, start = 0, end = text.length) {
  const edits = [];
  const re = /[＜<]?(主体|场景|图片|视频|音频)[ \t]*([1-9１-９][0-9０-９]*)[＞>]?/g;
  for (const match of text.matchAll(re)) {
   const token = match[0], kind = match[1], num = toHalfwidthDigits(match[2]);
   const left = match.index, right = left + token.length;
   if (left < start || right > end || scope.contains(left)) continue;
   if (/[＜<]/.test(text[left - 1] || '') || /[＞>0-9０-９]/.test(text[right] || '')) continue;
   const canonical = '<' + kind + num + '>';
   if (token === canonical) continue;
   edits.push({start:left, end:right, text:canonical});
  }
  return edits;
 }

 function manuscriptRange(flat, start, end) {
  const first = flat.segments.find(s => s.node && s.start <= start && start < s.end);
  const last = flat.segments.find(s => s.node && s.start < end && end <= s.end);
  if (!first || !last) return null;
  const range = document.createRange();
  range.setStart(first.node, first.nodeStart + start - first.start);
  range.setEnd(last.node, last.nodeStart + end - last.start);
  return range;
 }

 function manuscriptOffset(area, range, end) {
  const prefix = document.createRange();
  prefix.selectNodeContents(area);
  prefix.setEnd(end ? range.endContainer : range.startContainer,
                end ? range.endOffset : range.startOffset);
  return readFrom(prefix.cloneContents().childNodes, area).text.length;
 }

 function sliceRuns(runs, start, end) {
  let offset = 0;
  const result = [];
  for (const run of runs) {
   const limit = offset + run.text.length;
   if (start < limit && end > offset) result.push({
    color:run.color, text:run.text.slice(Math.max(0, start - offset), end - offset)
   });
   offset = limit;
   if (offset >= end) break;
  }
  return result;
 }

 function replaceRuns(area, range, runs) {
  const html = runs.length ? runsToEditableHtml(runs) : '';
  const selection = window.getSelection();
  area.focus({preventScroll:true});
  selection.removeAllRanges();
  selection.addRange(range);
  let ok = false;
  try {
   ok = document.execCommand(runs.length ? 'insertHTML' : 'delete', false, html);
  } catch (_) { ok = false; }
  if (!ok) {
   try {
    range.deleteContents();
    if (html) {
     const box = document.createElement('div');
     box.innerHTML = html;
     const frag = document.createDocumentFragment();
     let lastNode = null;
     while (box.firstChild) { lastNode = box.firstChild; frag.append(lastNode); }
     range.insertNode(frag);
     if (lastNode) { range.setStartAfter(lastNode); range.collapse(true); }
    }
    selection.removeAllRanges();
    selection.addRange(range);
    ok = true;
   } catch (_) { return false; }
  }
  syncColorAttributes(area);
  invalidateFlat(area);
  saveSelection();
  return true;
 }

 function completeTypedToken(area, suffix) {
  if (!pairsEnabled || !area.isContentEditable || area.dataset.composing) return false;
  const selection = window.getSelection();
  if (!selection?.isCollapsed || !selection.rangeCount || areaOf(selection.anchorNode) !== area) return false;
  const range = selection.getRangeAt(0);
  const flat = flatten(area);
  const end = manuscriptOffset(area, range, false);
  const m = flat.text.slice(0, end).match(/([＜<]?(主体|场景|图片|视频|音频)[ \t]*([1-9１-９][0-9０-９]*))$/);
  const token = m?.[1];
  if (!token || /[＞>0-9０-９]/.test(flat.text[end] || '')) return false;
  const start = end - token.length;
  if (/[＜<]/.test(flat.text[start - 1] || '') || protectedText(flat.text, false).contains(start)) return false;
  const selected = manuscriptRange(flat, start, end);
  if (!selected) return false;
  const canonical = '<' + m[2] + toHalfwidthDigits(m[3]) + '>';
  const tokenColor = sliceRuns(flat.runs, start, end)[0]?.color || activeColor;
  const runs = [{color: tokenColor, text: canonical}];
  if (suffix && suffix !== '>') runs.push({color:inputColorLocked ? activeColor : tokenColor, text:suffix});
  return replaceRuns(area, selected, runs);
 }

 function completeAfterComposition(area) {
  if (!pairsEnabled || !area?.isContentEditable || area.dataset.composing) return false;
  const selection = window.getSelection();
  if (!selection?.isCollapsed || !selection.rangeCount || areaOf(selection.anchorNode) !== area) return false;
  const range = selection.getRangeAt(0);
  const flat = flatten(area);
  const end = manuscriptOffset(area, range, false);
  const m = flat.text.slice(0, end).match(/([＜<]?(主体|场景|图片|视频|音频)[ \t]*([1-9１-９][0-9０-９]*))([，。、：；！？）》】\s])$/);
  if (!m) return false;
  const token = m[1], punct = m[4];
  const start = end - token.length - punct.length;
  if (/[＜<]/.test(flat.text[start - 1] || '') || protectedText(flat.text, false).contains(start)) return false;
  const canonical = '<' + m[2] + toHalfwidthDigits(m[3]) + '>';
  const selected = manuscriptRange(flat, start, end - punct.length);
  if (!selected) return false;
  const tokenColor = sliceRuns(flat.runs, start, end - punct.length)[0]?.color || activeColor;
  if (replaceRuns(area, selected, [{color: tokenColor, text: canonical}])) {
   selectOffsetRange(area, start + canonical.length + punct.length, start + canonical.length + punct.length);
   area.dispatchEvent(new Event('input', {bubbles:true}));
   return true;
  }
  return false;
 }

 function editManuscript(action) {
  const area = resolveTargetEditor();
  if (!area || area.dataset.composing) return;
  const flat = flatten(area);
  const scope = protectedText(flat.text, action === 'spaces');
  const selection = window.getSelection();
  const inArea = selection?.rangeCount && !selection.isCollapsed &&
   (areaOf(selection.anchorNode) === area || areaOf(selection.focusNode) === area);
  const range = document.createRange();
  let selected = false;
  if (inArea) {
   const raw = selection.getRangeAt(0).cloneRange();
   if (areaOf(raw.startContainer) !== area) raw.setStart(area, 0);
   if (areaOf(raw.endContainer) !== area) raw.setEnd(area, area.childNodes.length);
   if (!raw.collapsed) {
    range.setStart(raw.startContainer, raw.startOffset);
    range.setEnd(raw.endContainer, raw.endOffset);
    selected = true;
   }
  }
  if (!selected) range.selectNodeContents(area);
  const start = selected ? manuscriptOffset(area, range, false) : 0;
  const end = selected ? manuscriptOffset(area, range, true) : flat.text.length;
  if (scope.ambiguous && action === 'spaces') {
   root.note?.('请先检查【】、{}、《》是否配对，再清除空格');
   return;
  }
  const headingSpaces = new Set([...flat.text.matchAll(/^## /gm)].map(m => m.index + 2));
  const edits = action === 'spaces'
   ? [...flat.text.matchAll(/[ \t\u00a0\u3000]/g)]
     .filter(m => m.index >= start && m.index < end && !scope.contains(m.index) && !headingSpaces.has(m.index))
     .map(m => ({start:m.index, end:m.index + 1, text:''}))
   : tokenEdits(flat.text, scope, start, end);
  const ambiguous = scope.ambiguous ||
   flat.text.split('\n').some(line => line.split('（').length !== line.split('）').length);
  if (!edits.length) {
   root.note?.(action === 'spaces' ? '当前范围没有可清除的空格' :
    ambiguous ? '请检查文稿中未配对的符号' : '当前范围没有可自动补齐的编号');
   return;
  }
  const runs = [];
  let cursor = start;
  for (const edit of edits) {
   runs.push(...sliceRuns(flat.runs, cursor, edit.start));
   if (edit.text) {
    const adjacent = edit.end > edit.start ? edit.start : Math.max(0, edit.start - 1);
    runs.push({color:sliceRuns(flat.runs, adjacent, adjacent + 1)[0]?.color || activeColor, text:edit.text});
   }
   cursor = edit.end;
  }
  runs.push(...sliceRuns(flat.runs, cursor, end));
  let applied = replaceRuns(area, range, runs);
  if (!applied) {
   const fullRuns = [
    ...sliceRuns(flat.runs, 0, start),
    ...runs,
    ...sliceRuns(flat.runs, end, flat.text.length),
   ];
   write(area, fullRuns.map(r => r.text).join(''), fullRuns);
   applied = true;
  }
  if (applied) {
   area.dispatchEvent(new Event('input', {bubbles:true}));
   root.note?.(action === 'spaces' ? '已清除 ' + edits.length + ' 个空格' :
    '已补齐 ' + edits.length + ' 处编号符号' + (ambiguous ? '，请检查其他未配对符号' : ''));
  }
 }

 let completion=null;
 function closeCompletion(){
  completion?.menu.remove();
  completion=null;
 }
 function updateCompletion(area){
  closeCompletion();
  const selection=window.getSelection();
  if(!area.isContentEditable||area.dataset.composing||!selection?.isCollapsed||
     !selection.rangeCount||areaOf(selection.anchorNode)!==area)return;
  const range=selection.getRangeAt(0);
  const flat=read(area);
  const end=manuscriptOffset(area,range,false);
  const prefix=flat.text.slice(0,end).match(/<(主|图|视|音|场)$/)?.[0];
  if(!prefix)return;
  const owner=root.r2vTask?.();
  if(!owner)return;
  const label={image:'图片',video:'视频',audio:'音频'};
  const counts={};
  const tags=new Set();
  for(const asset of owner.assets||[]){
   if(!label[asset.role])continue;
   counts[asset.role]=(counts[asset.role]||0)+1;
   const number=asset.role_index||counts[asset.role];
   tags.add('<'+label[asset.role]+number+'>');
  }
  for(const markup of document.querySelectorAll('#quality-page:not([hidden]),#sections-doc .sec-input[data-sec]')){
   if(!markup.getClientRects().length)continue;
   for(const match of read(markup).text.matchAll(/<(?:主体|场景)[1-9]\d*>(?=[ \t]*[：:])/g))tags.add(match[0]);
  }
  const matches=[...tags].filter(tag=>tag.startsWith(prefix));
  if(!matches.length)return;
  const edit=manuscriptRange(flat,end-prefix.length,end);
  if(!edit)return;
  const box=edit.getBoundingClientRect();
  const menu=document.createElement('div');
  menu.className='manuscript-completion';
  menu.setAttribute('role','listbox');
  menu.setAttribute('aria-label','本题可用标签');
  const accept=tag=>{
   closeCompletion();
   if(root.r2vTask?.()?.id!==owner.id||area.dataset.composing||!area.isConnected)return;
   replaceRuns(area,edit,[{text:tag,color:area.dataset.activeColor||activeColor}]);
   area.focus({preventScroll:true});
  };
  const options=matches.map(tag=>{
   const option=document.createElement('button');
   option.type='button';
   option.setAttribute('role','option');
   option.tabIndex=-1;
   option.textContent=tag;
   option.onmousedown=event=>event.preventDefault();
   option.onclick=()=>accept(tag);
   menu.append(option);
   return option;
  });
  document.body.append(menu);
  const dimensions=menu.getBoundingClientRect();
  menu.style.left=Math.max(8,Math.min(box.left,innerWidth-dimensions.width-8))+'px';
  menu.style.top=Math.max(8,box.bottom+dimensions.height+5<innerHeight?box.bottom+5:box.top-dimensions.height-5)+'px';
  const state={area,menu,options,index:0,accept,matches};
  options[0].setAttribute('aria-selected','true');
  completion=state;
 }
 root.document?.addEventListener?.('pearcy-page-change',closeCompletion);
 root.document?.addEventListener?.('scroll',event=>{
  if(completion && !completion.menu.contains(event.target))closeCompletion();
 },true);
 root.document?.addEventListener?.('pointerdown',event=>{
  if(completion && !completion.menu.contains(event.target))closeCompletion();
 });
function bind(area) {
  area.addEventListener('input',()=>{if(!area.dataset.composing)queueMicrotask(()=>updateCompletion(area));});
  area.addEventListener('compositionstart',closeCompletion);
  area.addEventListener('compositionend',()=>queueMicrotask(()=>updateCompletion(area)));
  area.addEventListener('blur',closeCompletion);
  area.addEventListener('keydown',event=>{
   const state=completion;
   if(state?.area!==area||event.isComposing||area.dataset.composing)return;
   if(!['ArrowUp','ArrowDown','Enter','Escape'].includes(event.key)){
    if(['ArrowLeft','ArrowRight','Home','End','Tab'].includes(event.key))closeCompletion();
    return;
   }
   event.preventDefault();event.stopImmediatePropagation();
   if(event.key==='Enter'){state.accept(state.matches[state.index]);return;}
   if(event.key==='Escape'){closeCompletion();return;}
   state.options[state.index].setAttribute('aria-selected','false');
   state.index=(state.index+(event.key==='ArrowUp'?-1:1)+state.options.length)%state.options.length;
   state.options[state.index].setAttribute('aria-selected','true');
   state.options[state.index].scrollIntoView({block:'nearest'});
  },true);
  area.addEventListener('beforeinput', event => {
   if (event.inputType !== 'insertText' || !event.cancelable || event.isComposing ||
       !event.data || [...event.data].length !== 1 || /[\w０-９]/.test(event.data)) return;
   if (completeTypedToken(area, event.data)) event.preventDefault();
  });
  area.addEventListener('beforeinput', event => {
   if (event.defaultPrevented) return;
   if (!inputColorLocked || event.isComposing || area.dataset.composing) return;
   if ((event.inputType === 'insertText' || event.inputType === 'insertReplacementText') && typeof event.data === 'string' && event.data.length > 0) {
    const selection = window.getSelection();
    if (!selection?.rangeCount || areaOf(selection.anchorNode) !== area) return;
    const range = selection.getRangeAt(0).cloneRange();
    const start = manuscriptOffset(area, range, false);
    event.preventDefault();
    if (replaceRuns(area, range, [{text: event.data, color: activeColor}])) {
     selectOffsetRange(area, start + event.data.length, start + event.data.length);
     area.dispatchEvent(new Event('input', {bubbles: true}));
     saveSelection();
    }
    return;
   }
   if (!event.inputType?.startsWith('insert')) return;
   const selection = window.getSelection();
   if (!selection?.rangeCount || !selection.isCollapsed) return;
   document.execCommand('styleWithCSS', false, true);
   document.execCommand('foreColor', false, colorHex(activeColor));
   queueMicrotask(() => syncColorAttributes(area));
  });
  area.dataset.activeColor = area.dataset.activeColor || activeColor;
  area.addEventListener('focus', () => remember(area));
  area.addEventListener('pointerup', saveSelection);
  area.addEventListener('keyup', saveSelection);
  /* §7.1 IME 组合输入：composition 期间不插色、不清选区、不干扰组合。
   * Chromium/WebKit 把 composition 文本当普通 input 事件，但 selection 会随拼音变动；
   * 记录 composing 标志与起始偏移，compositionend 提交后再按锁定色精确着回。 */
  area.addEventListener('compositionstart', () => {
   area.dataset.composing = '1';
   const sel = window.getSelection();
   if (sel?.rangeCount && areaOf(sel.anchorNode) === area) {
    area.dataset.compStart = String(manuscriptOffset(area, sel.getRangeAt(0), false));
   } else {
    delete area.dataset.compStart;
   }
  });
  area.addEventListener('compositionend', event => {
   delete area.dataset.composing;
   const compStartRaw = area.dataset.compStart;
   delete area.dataset.compStart;
   const committed = typeof event?.data === 'string' ? event.data : '';
   if (inputColorLocked && committed && compStartRaw !== undefined) {
    const start = Number(compStartRaw);
    if (Number.isFinite(start) && start >= 0) {
     queueMicrotask(() => {
      invalidateFlat(area);
      const end = start + committed.length;
      if (read(area).text.slice(start, end) === committed) {
       selectOffsetRange(area, start, end);
       const sel = window.getSelection();
       if (sel?.rangeCount && !sel.isCollapsed) {
        if (replaceRuns(area, sel.getRangeAt(0).cloneRange(), [{text: committed, color: activeColor}])) {
         selectOffsetRange(area, end, end);
         area.dispatchEvent(new Event('input', {bubbles: true}));
        }
       }
      }
      saveSelection();
      completeAfterComposition(area);
     });
     return;
    }
   }
   saveSelection();
   queueMicrotask(() => completeAfterComposition(area));
  });
  area.addEventListener('input', event => {
   if (event?.inputType === 'historyUndo' || event?.inputType === 'historyRedo' || inputColorLocked) {
    syncColorAttributes(area);
   }
   invalidateFlat(area);
  }, true);
  let shiftPasteUntil = 0;
  area.addEventListener('keydown', event => {
   if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key.toLowerCase() === 'v') {
    shiftPasteUntil = Date.now() + 800;
   }
  }, true);
  area.addEventListener('paste', event => {
   event.preventDefault();
   // 关键顺序：saveSelection 必须在任何 execCommand 之前，且插入前不得执行
   // foreColor（它会折叠选区并把光标末尾写回缓存，导致「我好」→「我好你好」）。
   saveSelection();
   remember(area);
   area.dataset.activeColor = activeColor;
   const plainOnly = Date.now() <= shiftPasteUntil;
   shiftPasteUntil = 0;
   const html = plainOnly ? '' : (event.clipboardData?.getData('text/html') || '');
   const plainText = event.clipboardData?.getData('text/plain') || '';
   const richRuns = html ? parseClipboardRuns(html, plainText) : null;
   if (richRuns && richRuns.length) {
    insertRuns(area, richRuns);
   } else {
    insertText(area, plainText);
   }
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
   completeTypedToken(area, '');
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
   if (!pairsEnabled || !area.isContentEditable || event.isComposing || area.dataset.composing || event.ctrlKey || event.metaKey || event.altKey) return;
   const pair = PAIRED_SYMBOLS[event.key];
   if (!pair) {
    // 右符号跳过：光标后紧邻同一个闭符号时，键入闭符号只后移一格，不重复插入。
    const closing = Object.values(PAIRED_SYMBOLS).some(item => item[1] === event.key);
    if (!closing) return;
    const ahead = caretChar(area, 0);
    if (!ahead || ahead.char !== event.key) return;
    event.preventDefault();
    selectOffsetRange(area, ahead.offset + 1, ahead.offset + 1);
    return;
   }
   const selection = window.getSelection();
   if (!selection?.rangeCount || areaOf(selection.anchorNode) !== area) return;
   if (!selection.isCollapsed && areaOf(selection.focusNode) === area) {
    event.preventDefault();
    wrapPaired(area, pair);
    return;
   }
   // Collapsed caret: insert opening+closing pair and keep caret centered.
   if (pair[0] === '<' && caretChar(area, -1)?.char === '<') return;
   const range = selection.getRangeAt(0).cloneRange();
   const offset = manuscriptOffset(area, range, false);
   const color = inputColorLocked ? activeColor : ancestorColorOf(range.startContainer, area);
   event.preventDefault();
   if (replaceRuns(area, range, [{text: pair[0] + pair[1], color}])) {
    selectOffsetRange(area, offset + 1, offset + 1);
    area.dispatchEvent(new Event('input', {bubbles:true}));
   }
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
  async function readOsClipboard() {
   try {
    const res = await fetch(location.pathname + 'clipboard');
    if (res.ok) return await res.json();
   } catch (_) {}
   try {
    const text = await navigator.clipboard?.readText?.();
    if (typeof text === 'string') return {text, html: ''};
   } catch (_) {}
   return {text: '', html: ''};
  }
  function copyFromMenu() {
   restoreSelection(area);
   try { document.execCommand('copy'); } catch (_) {}
  }
  function cutFromMenu() {
   restoreSelection(area);
   try { document.execCommand('cut'); } catch (_) {}
  }
  async function pasteFromMenu(plainOnly) {
   const data = await readOsClipboard();
   restoreSelection(area);
   remember(area);
   const runs = !plainOnly && data?.html ? parseClipboardRuns(data.html, data.text || '') : null;
   if (runs && runs.length) insertRuns(area, runs);
   else if (data?.text) insertText(area, data.text);
   else root.note?.('剪贴板为空，或请直接按 ⌘V / Ctrl+V 粘贴');
  }
  function selectAllFromMenu() {
   area.focus({preventScroll:true});
   const sel = window.getSelection();
   const r = document.createRange();
   r.selectNodeContents(area);
   sel.removeAllRanges();
   sel.addRange(r);
   saveSelection();
  }
  area.addEventListener('contextmenu', event => {
   saveSelection();
   remember(area);
   const selection = window.getSelection();
   const hasSelection = selection?.rangeCount && !selection.isCollapsed &&
    areaOf(selection.anchorNode) === area;
   const editable = area.isContentEditable;
   const items = [];
   if (hasSelection) items.push(['复制', copyFromMenu]);
   if (hasSelection && editable) items.push(['剪切', cutFromMenu]);
   if (editable) {
    items.push(['粘贴', () => pasteFromMenu(false)]);
    items.push(['粘贴为纯文本', () => pasteFromMenu(true)]);
   }
   items.push(['全选', selectAllFromMenu]);
   items.push(['选中当前句', () => selectSentence(area)]);
   if (hasSelection && editable) {
    items.push(['移动所选文字', () => beginMove(area)]);
   }
   items.push(...(root.R2VQualityContextItems?.(area, hasSelection ? selection.getRangeAt(0).cloneRange() : null) || []));
   event.preventDefault();
   root.R2VSectionContextMenu?.(event, items);
  });
 }

 /* Take over ⌘C and ⌘X inside the editors. Synchronous setData is mandatory:
    an async round-trip to the Python backend cannot beat the user's ⌘V. */
 function handleCopyOrCut(event, isCut) {
  const selection = window.getSelection();
  if (!event.clipboardData || !selection?.rangeCount || selection.isCollapsed) return;
  const area = areaOf(selection.anchorNode);
  if (!area || areaOf(selection.focusNode) !== area) return;
  const range = selection.getRangeAt(0);
  const fragment = range.cloneContents();
  const inheritedColor = ancestorColorOf(range.commonAncestorContainer, area);
  const result = readFrom(fragment.childNodes, area, inheritedColor);
  if (!result.text) return;
  event.preventDefault();
  event.clipboardData.setData('text/html', clipboardHtml(result.runs, copyTarget));
  event.clipboardData.setData('text/plain', result.text);
  if (isCut && area.isContentEditable) {
   execWithSingleInput(area, () => {
    let removed = false;
    try { removed = document.execCommand('delete'); } catch (_) { removed = false; }
    if (!removed && selection.rangeCount) {
     selection.getRangeAt(0).deleteContents();
    }
    return true;
   });
  }
 }
 root.document?.addEventListener?.('copy', event => handleCopyOrCut(event, false), true);
 root.document?.addEventListener?.('cut', event => handleCopyOrCut(event, true), true);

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
   const target = resolveTargetEditor();
   if (target) applyColor(target, color);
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
  const pairedHost = document.getElementById('section-paired-tools');
  if (pairedHost) {
   if (!pairedHost.querySelector('#section-paired-toggle')) {
    const wrap = document.createElement('div');
    wrap.className = 'paired-symbols-wrap';
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.id = 'section-paired-toggle';
    trigger.textContent = '符号 ▾';
    trigger.title = '插入符号或包裹选区';
    trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-controls', 'section-paired-popover');
    const pop = document.createElement('div');
    pop.id = 'section-paired-popover';
    pop.className = 'paired-symbols-popover';
    pop.hidden = true;
    const existingPaired = [...pairedHost.querySelectorAll('[data-paired]')];
    existingPaired.forEach(btn => pop.append(btn));
    const closePairs = () => { pop.hidden = true; trigger.setAttribute('aria-expanded', 'false'); };
    trigger.addEventListener('mousedown', event => event.preventDefault());
    trigger.addEventListener('click', () => {
     saveSelection();
     pop.hidden = !pop.hidden;
     trigger.setAttribute('aria-expanded', String(!pop.hidden));
    });
    document.addEventListener('pointerdown', event => { if (!wrap.contains(event.target)) closePairs(); });
    host.addEventListener('keydown', event => { if (event.key === 'Escape') closePairs(); });
    wrap.append(trigger, pop);
    pairedHost.prepend(wrap);
    pairedHost._closePairs = closePairs;
   }
   for (const [action, label, title] of [
    ['symbols', '补齐符号', '补齐选区或当前编辑栏的编号标记'],
    ['spaces', '清除空格', '清除选区或当前编辑栏的空格，保留标题空格、换行和【】{}《》内的内容']
   ]) {
    if (pairedHost.querySelector('[data-manuscript-action="' + action + '"]')) continue;
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.manuscriptAction = action;
    button.textContent = label;
    button.title = title;
    button.addEventListener('mousedown', event => event.preventDefault());
    button.addEventListener('click', () => editManuscript(action));
    pairedHost.append(button);
   }
   pairedHost.querySelectorAll('[data-paired]').forEach(button => {
    const pair = button.dataset.paired;
    button.addEventListener('mousedown', event => {saveSelection();if(!button.draggable)event.preventDefault();});
    button.addEventListener('click', () => {
     const area = resolveTargetEditor();
     if (!area?.isContentEditable || area.dataset.composing) return;
     remember(area);
     const previous=ranges.get(area);
     area.focus({preventScroll:true});
     if(previous&&area.contains(previous.startContainer)){const sel=window.getSelection();sel.removeAllRanges();sel.addRange(previous);}
     if (pair.length === 1) {
      const selection = window.getSelection();
      if (!selection?.rangeCount || areaOf(selection.focusNode) !== area) return;
      const range = selection.getRangeAt(0).cloneRange();
      range.collapse(false);
      replaceRuns(area, range, [{text:pair, color:area.dataset.activeColor || activeColor}]);
     } else {
      wrapPaired(area, [pair[0], pair[1]]);
     }
     pairedHost._closePairs?.();
    });
   });
  }
  document.addEventListener('pointerdown', event => { if (!host.contains(event.target)) close(); });
  host.addEventListener('keydown', event => { if (event.key === 'Escape') close(); });
  updateToolbar();
 }
 root.document?.addEventListener?.('selectionchange', saveSelection);
root.R2VRichText = {COLORS, LABELS, FONT_SIZE_PT, colorHex, read, flatten, flattenFrom, write, bind,
 bindToolbar, applyColor, insertText, insertRuns, parseClipboardRuns, runsToEditableHtml,
 alignRunsToPlainText, resolveTargetEditor, editManuscript, tokenEdits, protectedText,
 buildDocumentHtml, buildSheetHtml, clipboardHtml,
 sheetValue, coloredSpan, getCopyTarget, setCopyTarget, wrapPaired, PAIRED_SYMBOLS,
 setPairsEnabled,
 get pairsEnabled() { return pairsEnabled; },
 get activeColor() { return activeColor; }};
})(typeof globalThis !== 'undefined' ? globalThis : this);
