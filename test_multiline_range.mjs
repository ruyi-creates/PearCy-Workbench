/* P0-4 多行 Range 回归：诊断文本与 DOM 偏移必须同源。
   用轻量 DOM 树模拟 span + br + div + p + 人工色 span，断言
   offsetToRange 取出的 Range 文本逐字等于诊断 token。 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const richSrc = fs.readFileSync(path.join(root, 'intake/t2v_rich.js'), 'utf8');
const tsSrc = fs.readFileSync(path.join(root, 'intake/timestamp_rules.js'), 'utf8');

/* ---------- 最小 DOM：只实现 flattenRange 需要的节点与 Range ---------- */
let TEXT = 3, ELEMENT = 1;
class TextNode {
  constructor(value) { this.nodeType = TEXT; this.nodeValue = String(value); }
  get textContent() { return this.nodeValue; }
}
const HEX2RGB = h => {
  const v = h.replace('#', '');
  return `rgb(${parseInt(v.slice(0,2),16)}, ${parseInt(v.slice(2,4),16)}, ${parseInt(v.slice(4,6),16)})`;
};
class Element {
  constructor(tag, children = []) {
    this.nodeType = ELEMENT; this.tagName = tag.toUpperCase();
    this.childNodes = children;
    this._color = '';
    const self = this;
    this.style = {
      get color() { return self._color ? HEX2RGB(self._color) : ''; },
      set color(v) { self._color = v; },
    };
  }
  get textContent() { return this.childNodes.map(c => c.textContent).join(''); }
}
class Range {
  constructor(doc) { this.doc = doc; }
  setStart(node, offset) { this.startNode = node; this.startOffset = offset; }
  setEnd(node, offset) { this.endNode = node; this.endOffset = offset; }
  toString() { return this.doc.textOf(this.startNode, this.startOffset, this.endNode, this.endOffset); }
  getClientRects() { return []; }
}
const doc = {
  createRange() { return new Range(this); },
  createElement() { return {style: {cssText: ''}, setAttribute() {}, append() {}, replaceChildren() {}}; },
  createDocumentFragment() { return {append() {}}; },
  textOf(a, ao, b, bo) {
    if (a === b) return a.nodeValue.slice(ao, bo);
    let out = '', started = false;
    for (const node of this._order) {
      if (node === a) { started = true; out += node.nodeValue.slice(ao); }
      else if (started) out += node.nodeValue;
      if (node === b) {
        out = out.slice(0, out.length - (node.nodeValue.length - bo));
        break;
      }
    }
    return out;
  },
};

function ctx() {
  const context = {
    console, setTimeout, clearTimeout,
    Node: {TEXT_NODE: TEXT, ELEMENT_NODE: ELEMENT},
    NodeFilter: {SHOW_TEXT: 4},
    localStorage: {getItem: () => null, setItem: () => {}},
    addEventListener: () => {},
    document: doc,
    getComputedStyle: () => ({position: 'relative', color: 'rgb(31, 35, 41)'}),
  };
  context.globalThis = context;
  context.window = context;
  vm.createContext(context);
  vm.runInContext(richSrc, context);
  vm.runInContext(tsSrc, context);
  return context;
}
const norm = value => JSON.parse(JSON.stringify(value));

/* 构造 DOM 并把所有文本节点登记到 doc._order，供 Range.toString 还原。 */
function mount(children) {
  const area = new Element('div', children);
  doc._order = [];
  const walk = n => { if (n.nodeType === TEXT) doc._order.push(n); else (n.childNodes || []).forEach(walk); };
  walk(area);
  return area;
}
const t = value => new TextNode(value);
const br = () => new Element('br');
const el = (tag, ...children) => new Element(tag, children);

/* 从诊断结果里取 Range，断言逐字等于 token。 */
function assertRanges(area, context, expectedTokens) {
  const flat = context.R2VRichText.flatten(area);
  const result = context.R2VTimestampRules.timestampDiagnostics(flat.text);
  const tokens = result.diagnostics.map(d => d.token);
  assert.deepEqual(norm(tokens), norm(expectedTokens));
  for (const item of result.diagnostics) {
    const range = context.R2VTimestampRules.offsetToRange(area, item.start, item.end, flat);
    assert.ok(range, 'Range 不应为 null：' + item.token);
    assert.equal(range.toString(), item.token,
      'Range 文本必须与诊断 token 逐字一致：' + item.token);
  }
  return {flat, result};
}

/* 1. span + br + span，问题在第二行（复核指定形态 1）。 */
{
  const c = ctx();
  const area = mount([el('span', t('第3秒，甲。')), br(), el('span', t('第3秒，乙。'))]);
  const out = assertRanges(area, c, ['第3秒']);
  assert.equal(out.flat.text, '第3秒，甲。\n第3秒，乙。');
}

/* 2. 多个 div 段落，问题在第三行以后（形态 2）。 */
{
  const c = ctx();
  const area = mount([
    el('div', t('第1秒，起。')),
    el('div', t('第2秒，承。')),
    el('div', t('第9秒，转。')),
    el('div', t('第9秒，合。')),
  ]);
  assertRanges(area, c, ['第9秒']);
}

/* 3. p 段落与空行、连续换行（形态 3）。 */
{
  const c = ctx();
  const area = mount([
    el('p', t('第4秒，一。')), br(), br(),
    el('p', t('第4秒，二。')),
  ]);
  assertRanges(area, c, ['第4秒']);
}

/* 4. 时间戳前后有不同人工颜色 span（形态 4，副本零污染）。 */
{
  const c = ctx();
  const red = el('span', t('第5秒，')); red.style.color = '#c00000';
  const green = el('span', t('第5秒，后。')); green.style.color = '#2EA121';
  const area = mount([red, green]);
  const out = assertRanges(area, c, ['第5秒']);
  // colorOf 返回飞书色名（red/green）或 hex 原值。
  assert.ok(out.flat.runs.some(r => ['red', '#C00000'].includes(r.color)),
    JSON.stringify(out.flat.runs));
  assert.ok(out.flat.runs.some(r => ['green', '#2EA121'].includes(r.color)));
}

/* 5. 一行重复、多行重复、非相邻重复、倒置（形态 5）。 */
{
  const c = ctx();
  const area = mount([
    el('div', t('第1秒，起。第3秒，承。第1秒，重复。')),
    el('div', t('第7秒，转。')),
    el('div', t('第5秒，倒置。第7秒，又重复。')),
  ]);
  const out = assertRanges(area, c, ['第1秒', '第5秒', '第7秒']);
  const rules = out.result.diagnostics.map(d => d.rule);
  assert.ok(rules.includes('duplicate') && rules.includes('reversed'));
}

/* 6. 完整原始文稿（fixtures 相对路径），而非拼凑 token。 */
{
  const c = ctx();
  const raw = fs.readFileSync(path.join(here, 'fixtures/task-with-annotation.txt'), 'utf8');
  // 完整原始文稿 = 从第一个「## 任务类型」到文件末尾的最后一个带时间戳段落。
  const start = raw.lastIndexOf('## 任务类型');
  const manuscript = raw.slice(start, raw.lastIndexOf('第15秒') + 4);
  assert.ok(manuscript.includes('第3秒'), '原始文稿应含时间戳');
  assert.ok(manuscript.includes('第3秒'), '原始文稿应含时间戳');
  const area = mount([el('div', t(manuscript))]);
  const flat = c.R2VRichText.flatten(area);
  const result = c.R2VTimestampRules.timestampDiagnostics(flat.text);
  assert.equal(result.events.length, 7, '真实文稿应有 7 个时间戳事件');
  assert.deepEqual(norm(result.diagnostics), [],
    '原始文稿不应出现重复/倒置');
}

console.log('multiline range: 6 groups passed');
