/* 4.9.0 前端校对层回归。
 *
 * 关键原则：只提供真实页面存在的访问器（window.r2vTask），不再注入 task()，
 * 否则会遮住「顶层 const task 不挂 window」这类真实故障。
 *
 * 覆盖：当前题访问、输入后重诊断、过期返回丢弃、R2V 整篇偏移换算、
 *      runs 感知改写（颜色保真 + 一次撤销）、复制前检查边界。
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync('intake/proofread.js', 'utf8');

/* ---------------- 最小 DOM ---------------- */
function makeDocument() {
  const nodes = new Map();
  const listeners = new Map();
  function element(tag = 'div') {
    const node = {
      tagName: tag.toUpperCase(), nodeType: 1, childNodes: [], dataset: {}, attributes: {},
      style: {cssText: '', setProperty() {}}, hidden: false, contentEditable: 'true',
      classList: {add() {}, remove() {}, toggle() {}, contains() { return false; }},
      textContent: '', _innerHTML: '',
      append(...items) { this.childNodes.push(...items); },
      replaceChildren(...items) { this.childNodes = items; },
      remove() {},
      addEventListener(type, fn) {
        if (!listeners.has(this)) listeners.set(this, {});
        listeners.get(this)[type] = fn;
      },
      removeEventListener() {},
      dispatchEvent(event) {
        const map = listeners.get(this) || {};
        for (const type of [event?.type, event]) {
          if (type && map[type]) map[type]({target: this, type});
        }
        return true;
      },
      setAttribute(key, value) { this.attributes[key] = value; },
      getAttribute(key) { return this.attributes[key] ?? null; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
      getBoundingClientRect() { return {left: 0, top: 0, right: 400, bottom: 100, width: 400, height: 100}; },
      closest() { return null; },
      focus() {}, scrollIntoView() {},
      get isConnected() { return true; },
      set innerHTML(value) {
        this._innerHTML = String(value);
        for (const match of String(value).matchAll(/id="([^"]+)"/g)) {
          const child = element('button');
          child.id = match[1];
          nodes.set(match[1], child);
          this.childNodes.push(child);
        }
      },
      get innerHTML() { return this._innerHTML; },
    };
    return node;
  }
  const body = element('body');
  const sections = element('div'); sections.id = 'sections-doc';
  const quality = element('div'); quality.id = 'quality-page'; quality.hidden = true;
  const parent = element('div');
  nodes.set('sections-doc', sections);
  nodes.set('quality-page', quality);
  const sectionsAreas = [];
  return {
    body, sections, quality, parent, sectionsAreas, nodes, listeners,
    activeElement: null,
    getElementById(id) { return nodes.get(id) || null; },
    querySelector() { return null; },
    querySelectorAll(selector) {
      if (String(selector).includes('sec-input')) return sectionsAreas;
      return [];
    },
    createElement(tag) { return element(tag); },
    createDocumentFragment() { return element('fragment'); },
    createRange() {
      return {
        setStart() {}, setEnd() {},
        getClientRects() { return [{left: 0, top: 0, bottom: 18, width: 40, height: 18}]; },
        startContainer: {nodeType: 3, parentElement: quality}, startOffset: 0,
      };
    },
    addEventListener() {},
  };
}

const doc = makeDocument();
/* 浏览器里 window === globalThis；测试必须保持同构，否则 root.R2VRichText 取不到。 */
const window = {document: doc};
window.window = window;

/* ---------------- 受控富文本桩（记录写入内容，验证颜色保真） ---------------- */
let richStore = {text: '', runs: [], segments: []};
let writes = [];
const richStub = {
  read() { return {text: richStore.text, runs: richStore.runs.map(run => ({...run})), segments: []}; },
  flatten() { return {text: richStore.text, runs: richStore.runs.map(run => ({...run})), segments: []}; },
  write(area, text, runs) {
    writes.push({text, runs: runs.map(run => ({...run}))});
    richStore = {text, runs: runs.map(run => ({...run})), segments: []};
  },
  insertText() {},
};
window.R2VRichText = richStub;

/* ---------------- 载入模块 ---------------- */
let apiCalls = [];
let apiHandler = async () => ({message: JSON.stringify({task_id: 'T1', findings: []})});
const dialogs = [];
const sandbox = {
  window, document: doc, globalThis: null,
  Node: {TEXT_NODE: 3, ELEMENT_NODE: 1},
  Event: class { constructor(type) { this.type = type; } },
  console, setTimeout, clearTimeout,
  getComputedStyle: () => ({position: 'relative'}),
  localStorage: {getItem: () => null, setItem() {}},
  requestAnimationFrame: fn => fn(), cancelAnimationFrame() {},
  getSelection: () => ({rangeCount: 0, isCollapsed: true, removeAllRanges() {}, addRange() {}, toString: () => ''}),
  innerWidth: 1200, innerHeight: 800,
  MutationObserver: class { observe() {} },
  api: async (action, payload) => { apiCalls.push({action, payload}); return apiHandler(action, payload); },
  // 只暴露真实页面存在的访问器：r2vTask。故意不提供 task()。
  r2vTask: () => ({id: 'T1', project: 't2v', assets: [], duration: 6}),
  r2vDocMode: () => 'sections',
  note() {},
  showDialog(html, ready) {
    dialogs.push(html);
    const box = doc.createElement('div');
    box.innerHTML = html;   // 让浮层里的按钮 id 进入元素表，模拟真实弹窗
    ready?.();
  },
  hideDialog() {},
};
sandbox.globalThis = sandbox;
sandbox.window = sandbox;
sandbox.document = doc;
sandbox.R2VRichText = richStub;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, {filename: 'proofread.js'});

const pf = sandbox.R2VProofread;
assert.ok(pf, '校对模块应挂载');

/* ---------------- 1. 当前题访问：只认 r2vTask ---------------- */
assert.equal(JSON.stringify(pf.currentTask),
  JSON.stringify({id: 'T1', project: 't2v', assets: [], duration: 6}),
  'currentTask 必须走 r2vTask，不能依赖 window.task');

/* ---------------- 2. 首次诊断走真实接口 ---------------- */
apiHandler = async () => ({message: JSON.stringify({
  task_id: 'T1', findings: [{id: 'PF-0001', rule_id: 'PF-TIME-OVERLAP', field: '自然指令',
    start: 0, end: 4, level: 'serious', reason: '时间段重叠', fix: '', locations: [{start: 0, end: 4}]}],
})});
richStore = {text: '0-3秒，<主体1>点头。', runs: [{text: '0-3秒，<主体1>点头。', color: 'black'}], segments: []};
const area = doc.createElement('div');
area.id = 't2v-section-5';
area.dataset.sec = '自然指令';
doc.parent.appendChild = () => {};
area.parentElement = doc.parent;
doc.sectionsAreas.push(area);
pf.bind();

await pf.refresh({force: true});
assert.equal(apiCalls.at(-1).action, 'proofread_check', '应调用统一诊断接口');
assert.equal(pf.findings.length, 1, '诊断结果应进入模块状态');

/* ---------------- 3. 输入后必须重新诊断（只重画旧结果不算） ---------------- */
const before = apiCalls.length;
richStore = {text: '0-2秒，<主体8>微笑。', runs: [{text: '0-2秒，<主体8>微笑。', color: 'black'}], segments: []};
const inputHandler = doc.listeners.get(area)?.input;
assert.ok(inputHandler, '编辑器应绑定 input 事件');
inputHandler();
await new Promise(resolve => setTimeout(resolve, 320));
assert.ok(apiCalls.length > before, '编辑后必须重新请求诊断，而不是只重画旧结果');
assert.equal(apiCalls.at(-1).payload.fields['自然指令'], '0-2秒，<主体8>微笑。', '重算应携带最新正文');

/* ---------------- 4. 过期返回丢弃 ---------------- */
let release;
apiHandler = (action, payload) => new Promise(resolve => {
  release = () => resolve({message: JSON.stringify({task_id: 'T1',
    findings: [{id: 'OLD', rule_id: 'PF-OLD', field: '自然指令', start: 0, end: 1,
      level: 'review', reason: '旧结果', locations: [{start: 0, end: 1}]}]})});
});
const slow = pf.refresh({force: true});
apiHandler = async () => ({message: JSON.stringify({task_id: 'T1',
  findings: [{id: 'NEW1', rule_id: 'PF-NEW1', field: '自然指令', start: 0, end: 1,
    level: 'review', reason: '新结果A', locations: [{start: 0, end: 1}]},
    {id: 'NEW2', rule_id: 'PF-NEW2', field: '自然指令', start: 0, end: 1,
     level: 'review', reason: '新结果B', locations: [{start: 0, end: 1}]}]})});
richStore = {text: '0-1秒，<主体9>挥手。', runs: [{text: '0-1秒，<主体9>挥手。', color: 'black'}], segments: []};
await pf.refresh({force: true});
release();
await slow;
assert.equal(pf.findings.length, 2, '过期请求的返回必须被丢弃，不能覆盖较新结果');
assert.equal(pf.findings[0].reason, '新结果A');

/* ---------------- 5. R2V 整篇偏移换算：字段局部 → 整篇 ---------------- */
const quality = doc.quality;
quality.hidden = false;
const wholeText = '## 提示\n参考<音频9>。\n\n## 输入描述\n<图片1>：室内。';
richStore = {text: wholeText, runs: [{text: wholeText, color: 'black'}], segments: []};
const mapped = pf.resolveOffset('提示', 2, 6);
assert.ok(mapped, '整篇稿必须能把字段偏移映射到整篇');
assert.equal(mapped.area, quality);
assert.equal(mapped.start, wholeText.indexOf('参考') + 2, '整篇偏移必须计入章节头长度');

/* ---------------- 6. runs 感知改写：颜色保真 + 一次撤销 ---------------- */
doc.sectionsAreas.length = 0;
doc.sectionsAreas.push(area);
quality.hidden = true;
richStore = {
  text: 'A<主体1>B',
  runs: [{text: 'A', color: 'black'}, {text: '<主体1>', color: 'green'}, {text: 'B', color: 'red'}],
  segments: [],
};
writes = [];
pf.applyEdits([{field: '自然指令', start: 1, end: 6, to: '<主体5>'}]);
assert.equal(writes.length, 1, '多处编辑应合并为一次写入（一次撤销）');
assert.equal(writes[0].text, 'A<主体5>B');
assert.equal(JSON.stringify(writes[0].runs.map(run => [run.text, run.color])),
  JSON.stringify([['A', 'black'], ['<主体5>', 'green'], ['B', 'red']]),
  '改写必须保留各段人工颜色，不能整段变黑');
assert.ok(pf.undoBatch(), '批量改写应可一次撤销');
assert.equal(richStore.text, 'A<主体1>B', '撤销后恢复原文');

/* ---------------- 7. 复制前检查边界 ---------------- */
let copied = 0;
apiHandler = async (action) => {
  if (action === 'proofread_check') return {message: JSON.stringify({task_id: 'T1', findings: []})};
  return {message: JSON.stringify({status: 'findings', count: 2,
    serious: [{id: 'S1', level: 'serious', field: '提示', reason: '缺定义'}],
    review: [{id: 'R1', level: 'review', field: '输入描述', reason: '待核对'}], format: []})};
};
const blockedPromise = pf.guardCopy(() => { copied += 1; }, '');
await new Promise(resolve => setTimeout(resolve, 0));
assert.ok(dialogs.at(-1).includes('复制前检查'), '应弹出分级复查浮层');
assert.ok(dialogs.at(-1).includes('整篇全部字段'), '整篇复制必须复查全部字段');
doc.getElementById('pf-back').onclick();
assert.equal(await blockedPromise, false, '返回修改应中止复制');
assert.equal(copied, 0, '有问题时不得直接复制');

apiHandler = async (action) => action === 'proofread_check'
  ? {message: JSON.stringify({task_id: 'T1', findings: []})}
  : {message: JSON.stringify({status: 'static_preflight_passed', count: 0,
      serious: [], review: [], format: []})};
await pf.guardCopy(() => { copied += 1; }, '');
assert.equal(copied, 1, '无问题时按原流程复制');

apiHandler = async () => { throw new Error('后端未就绪'); };
const failedPromise = pf.guardCopy(() => { copied += 1; }, '');
await new Promise(resolve => setTimeout(resolve, 0));
assert.ok(dialogs.at(-1).includes('检查未完成'), '异常状态必须显式展示给用户');
doc.getElementById('pf-back').onclick();
assert.equal(await failedPromise, false);
assert.equal(copied, 1, '检查异常时不得静默放行');

console.log('test_proofread_ui.mjs PASS');
