/* T2V 标注/质检工作模式行为测试（复核 DOC-01）。
 * 用 VM 加载真实 t2v_workmode.js，断言：面板驱动真实 docMode、切换前落盘、
 * 保存失败不切换、切题中断不误切，且模块不再自建模式状态。
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(here, '..');
const src = fs.readFileSync(path.join(root, 'intake/t2v_workmode.js'), 'utf8');

class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.style = {};
    this.dataset = {};
    this._text = '';
    this.hidden = false;
    this.className = '';
    this.value = '';
    this.listeners = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  querySelector(sel) { return all(this).find(n => matches(n, sel)) || null; }
  querySelectorAll(sel) { return all(this).filter(n => matches(n, sel)); }
  get textContent() { return this._text || this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this._text = String(v); this.children = []; }
  set innerHTML(html) { this._html = html; this.children = parseButtons(html); }
  get innerHTML() { return this._html || ''; }
  after(node) { if (this._registry) this._registry.set(node.id, node); }
}
function all(node) {
  const out = [];
  const walk = n => { for (const c of n.children || []) { out.push(c); walk(c); } };
  walk(node);
  return out;
}
function matches(node, sel) {
  if (sel.startsWith('[data-wm=')) return node.dataset.wm === sel.match(/data-wm="?([^"\]]+)/)?.[1];
  if (sel.startsWith('#')) return node.id === sel.slice(1);
  if (sel.startsWith('.')) return node.className.split(/\s+/).includes(sel.slice(1));
  return node.tagName === sel.toUpperCase();
}
function parseButtons(html) {
  const out = [];
  const re = /<button[^>]*data-wm="([^"]+)"[^>]*>/g;
  let m;
  while ((m = re.exec(html))) {
    const node = new Node('button');
    node.dataset.wm = m[1];
    out.push(node);
  }
  for (const id of ['t2v-v1-source', 't2v-v2-source', 't2v-wm-opinion', 't2v-wm-status']) {
    if (html.includes('id="' + id + '"')) { const n = new Node('div'); n.id = id; out.push(n); }
  }
  for (const cls of ['t2v-wm-v1', 't2v-wm-v2']) {
    if (html.includes(cls)) { const n = new Node('div'); n.className = cls; out.push(n); }
  }
  if (html.includes('t2v-wm-opinion-label')) { const n = new Node('label'); n.id = 't2v-wm-opinion-label'; out.push(n); }
  return out;
}

/* 真实页面的三件套：r2vTask 取当前题、r2vDocMode 读真实模式、setDocMode 改真实模式。 */
function makeContext(owner, options = {}) {
  const tabs = new Node('div');
  tabs.id = 'review-tabs';
  const registry = new Map([['review-tabs', tabs]]);
  tabs._registry = registry;
  const body = new Node('body');
  body.append(tabs);
  const doc = {
    body,
    readyState: 'complete',
    getElementById: id => registry.get(id) ||
      [...registry.values()].flatMap(node => all(node)).find(n => n.id === id) ||
      all(body).find(n => n.id === id) || null,
    createElement: tag => new Node(tag),
    addEventListener: () => {},
    activeElement: null,
  };
  const calls = {flush: [], docMode: [], api: [], note: []};
  let state = {current: owner, docMode: options.docMode || 'sections'};
  let saveError = options.saveError || null;
  const ctx = {
    console, setTimeout, clearTimeout,
    document: doc,
    renderDocs() {},
    note: text => calls.note.push(text),
    api: async (action, data) => { calls.api.push({action, data}); return {message: 'ok'}; },
    R2VRichText: {read: () => ({text: '', runs: []}), colorHex: () => '#000'},
    r2vTask: () => state.current,
    r2vDocMode: () => state.docMode,
    setDocMode: next => { calls.docMode.push(next); state.docMode = next; return next; },
    flushSections: async id => {
      calls.flush.push(id);
      if (typeof saveError === 'function') await saveError(state);
      else if (saveError) throw new Error(saveError);
    },
  };
  ctx.globalThis = ctx;
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  return {ctx, doc, calls, state: () => state, setState: next => { state = {...state, ...next}; }};
}

const V2 = {基调: '冷调', 场景: '教室', 主体: '学生', 画面元素: '板书', 总结: '总结', 自然指令: '指令'};

/* 1. 面板模式来自真实 docMode，不再由 localStorage 自说自话。 */
{
  const owner = {id: 'a', project: 't2v', t2v_v1_fields: {风格特点: 'x'}, t2v_v2_fields: null};
  const {ctx, doc} = makeContext(owner, {docMode: 'sections'});
  assert.equal(ctx.R2VT2VWorkMode.mode(), 'annotate');
  assert.equal(doc.getElementById('t2v-workmode').querySelector('#t2v-wm-opinion-label').hidden, true);
  // 真实 docMode 变了，面板立刻跟着变（单向：docMode 是唯一状态）。
  const other = makeContext(owner, {docMode: 'markc'});
  assert.equal(other.ctx.R2VT2VWorkMode.mode(), 'quality');
  assert.equal(other.doc.getElementById('t2v-workmode').querySelector('#t2v-wm-opinion-label').hidden, false);
}

/* 2. 点击「标注工作稿」必须真的切 docMode=sections，且切换前先落盘。 */
{
  const owner = {id: 'b', project: 't2v', t2v_v1_fields: {风格特点: 'x'}, t2v_v2_fields: V2};
  const {ctx, calls, state} = makeContext(owner, {docMode: 'markc'});
  await ctx.R2VT2VWorkMode.set('annotate', true);
  assert.deepEqual(calls.flush, ['b'], '切换前必须 flushSections(当前题)');
  assert.deepEqual(calls.docMode, ['sections'], '必须改真实 docMode');
  assert.equal(state().docMode, 'sections');
  assert.equal(ctx.R2VT2VWorkMode.mode(), 'annotate');
  assert.ok(calls.note.some(t => t.includes('标注工作稿')), '需要给用户可见反馈');
}

/* 3. 点击「质检工作稿」切到 markc；真实模式已一致时不得重复 flush。 */
{
  const owner = {id: 'c', project: 't2v', t2v_v1_fields: {风格特点: 'x'}, t2v_v2_fields: V2};
  const {ctx, calls} = makeContext(owner, {docMode: 'sections'});
  await ctx.R2VT2VWorkMode.set('quality', true);
  assert.deepEqual(calls.docMode, ['markc']);
  const before = calls.flush.length;
  await ctx.R2VT2VWorkMode.set('quality', true);
  assert.equal(calls.flush.length, before, '已是该文稿时不应再次保存/切换');
  assert.equal(calls.docMode.length, 1);
}

/* 4. 保存失败不得静默切换，否则新稿会覆盖旧稿。 */
{
  const owner = {id: 'd', project: 't2v', t2v_v1_fields: {风格特点: 'x'}, t2v_v2_fields: V2};
  const {ctx, calls, doc, state} = makeContext(owner, {docMode: 'markc', saveError: '磁盘只读'});
  await ctx.R2VT2VWorkMode.set('annotate', true);
  assert.deepEqual(calls.docMode, [], '保存失败不得改 docMode');
  assert.equal(state().docMode, 'markc');
  const panel = doc.getElementById('t2v-workmode');
  assert.match(panel.querySelector('#t2v-wm-status').textContent, /保存失败/);
}

/* 5. 保存期间切题：不得把旧题的模式切到新题上。 */
{
  const owner = {id: 'e', project: 't2v', t2v_v1_fields: {风格特点: 'x'}, t2v_v2_fields: V2};
  const other = {id: 'f', project: 't2v', t2v_v1_fields: {风格特点: 'y'}, t2v_v2_fields: V2};
  const {ctx, calls, setState} = makeContext(owner, {
    docMode: 'markc',
    saveError: async () => { setState({current: other}); },
  });
  await ctx.R2VT2VWorkMode.set('annotate', true);
  assert.deepEqual(calls.docMode, [], '切题后不得继续切换文稿');
}

/* 6. 静态接线：真实模式只能由 review.html 暴露，模块必须用它。 */
{
  const html = fs.readFileSync(path.join(root, 'intake/review.html'), 'utf8');
  assert.ok(/window\.r2vTask\s*=\s*task/.test(html), 'review.html 必须暴露 r2vTask');
  assert.ok(/window\.r2vDocMode\s*=\s*\(\)\s*=>\s*docMode/.test(html), '必须暴露真实 docMode');
  assert.ok(/window\.setDocMode\s*=/.test(html), '必须暴露可写入口');
  assert.ok(/\?docMode\)/.test(html.replace(/\s+/g, '').replace('quality', ' quality ')) ||
            html.includes("kind==='quality'?'markc':'sections'"), '必须写死标注=sections / 质检=markc');
  const moduleSrc = fs.readFileSync(path.join(root, 'intake/t2v_workmode.js'), 'utf8');
  assert.ok(/root\.r2vDocMode/.test(moduleSrc), '模块必须从 r2vDocMode 反推面板状态');
  assert.ok(/root\.flushSections/.test(moduleSrc), '模块必须在切换前落盘');
  assert.ok(/root\.setDocMode/.test(moduleSrc), '模块必须调用真实切换入口');
  assert.ok(!/localStorage/.test(moduleSrc), '不得再用 localStorage 自存一套模式');
  assert.ok(!/safeSet/.test(moduleSrc), '不得再自存模式');
  const t2vSrc = fs.readFileSync(path.join(root, 'intake/t2v.js'), 'utf8');
  assert.ok(/function isAlternate/.test(t2vSrc), '真实文稿仍由 isAlternate 决定，不得另起一套');
}

/* 7. 降级：页面没接好时隐藏面板、不抛错。 */
{
  const owner = {id: 'g', project: 't2v', t2v_v1_fields: {风格特点: 'x'}, t2v_v2_fields: null};
  const {ctx, doc} = makeContext(owner, {});
  delete ctx.r2vTask;
  ctx.R2VT2VWorkMode.render();
  assert.equal(doc.getElementById('t2v-workmode').hidden, true);
}

console.log('test_t2v_workmode: 7 groups PASS');
