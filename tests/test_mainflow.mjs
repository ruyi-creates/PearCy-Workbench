/* 提交路由行为测试：T2V / R2V 都从正常入口分流，不串项目。
   在 VM 中执行 r2v_mainflow.js，构造最小 DOM，直接断言 R2VProject.route()。 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const flow = fs.readFileSync('intake/r2v_mainflow.js', 'utf8');
const html = fs.readFileSync('intake/review.html', 'utf8');
const py = fs.readFileSync('intake/review_ui.py', 'utf8');
const fixtures = fs.readFileSync('tests/fixtures/task-machine-only.txt', 'utf8');

/* ---------- 最小 DOM ---------- */
class Node {
  constructor(tag = 'div') {
    this.tagName = tag.toUpperCase(); this.children = []; this.hidden = false;
    this.innerHTML = ''; this.textContent = ''; this.checked = false; this.value = '';
    this.dataset = {}; this.style = {};
  }
  append(...nodes) { this.children.push(...nodes); nodes.forEach(n => { if (n) n.parent = this; }); }
  replaceChildren(...nodes) { this.children = nodes; nodes.forEach(n => { if (n) n.parent = this; }); }
  insertBefore(node) { this.children.unshift(node); if (node) node.parent = this; }
  querySelector(sel) { return find(this, sel); }
  querySelectorAll(sel) { return all(this, sel); }
  addEventListener(type, fn) { (this.listeners ||= {})[type] = fn; }
  get firstChild() { return this.children[0] || null; }
  get parentElement() { return this.parent || null; }
  set className(v) { this._class = v; }
  get className() { return this._class || ''; }
  set innerHTML(html) {
    this.children = [];
    const tags = ['input', 'label', 'div', 'details', 'summary', 'p', 'span'];
    const re = /<([a-z]+)([^>]*)>/gi;
    let m;
    while ((m = re.exec(html))) {
      if (!tags.includes(m[1])) continue;
      const node = new Node(m[1]);
      const attrs = m[2] || '';
      const nm = /name="([^"]+)"/.exec(attrs);
      const vl = /value="([^"]+)"/.exec(attrs);
      const cl = /class="([^"]+)"/.exec(attrs);
      if (nm) node.name = nm[1];
      if (vl) node.value = vl[1];
      if (cl) node.className = cl[1];
      this.append(node);
    }
    this._html = html;
  }
  get innerHTML() { return this._html || ''; }
}
function all(node, sel) {
  const out = [];
  const inputName = /^input\[name="([^"]+)"\]$/.exec(sel);
  const cls = sel.startsWith('.') ? sel.slice(1) : '';
  const walk = n => {
    for (const c of n.children || []) {
      const hit = inputName
        ? (c.tagName === 'INPUT' && c.name === inputName[1])
        : cls ? (c.className || '').split(/\s+/).includes(cls)
              : c.tagName === sel.toUpperCase();
      if (hit) out.push(c);
      walk(c);
    }
  };
  walk(node);
  return out;
}
function find(node, sel) { return all(node, sel)[0] || null; }

const inputBody = new Node('div');
const pasteShell = new Node('div');
inputBody.append(pasteShell);
inputBody.className = 'panel input pbody';
const doc = {
  querySelector(sel) { return sel.includes('.panel.input .pbody') ? inputBody : null; },
  createElement(tag) { return new Node(tag); },
  getElementById() { return null; },
};
const store = new Map();
const context = {
  document: doc, Node, console,
  localStorage: {getItem: k => store.get(k) || null, setItem: (k, v) => store.set(k, v)},
};
context.globalThis = context; context.window = context;
vm.createContext(context);
vm.runInContext(flow, context);

const project = context.R2VProject;
assert.ok(project && typeof project.route === 'function', '项目路由函数应导出');

/* ---------- 1. T2V 走 ingest，project=t2v ---------- */
{
  const t2vText = 'raw_id\tsample_id\t视频地址\tcaption_v2\n' +
    'abc\tabc123\thttps://x.test/a.mp4\t## 基调\n色彩明快';
  const route = project.route(t2vText, 'r2v', 'core');
  assert.equal(route.action, 'ingest');
  assert.equal(route.project, 't2v');
  assert.equal(route.payload.text, t2vText);
}

/* ---------- 2. R2V 文稿的章节不应误判为 T2V ---------- */
{
  const text = '第1行\t## 基调\n明快\n## 场景\n教室\n## 主体\n学生';
  assert.equal(project.detect(text), '');
  assert.equal(project.route(text, 'r2v', 'core').action, 'r2v_ingest');
}

/* ---------- 3. 真实 R2V 样本从正常入口提交仍走三块抓取 ---------- */
{
  const route = project.route(fixtures, 'r2v', 'core');
  assert.equal(route.action, 'r2v_ingest');
  assert.equal(route.project, 'r2v');
  assert.equal(route.payload.text, fixtures);
}

/* ---------- 4. R2V 高级旧映射仍独立 ---------- */
{
  const route = project.route(fixtures, 'r2v', 'advanced');
  assert.equal(route.action, 'ingest');
  assert.equal(route.project, 'r2v');
}

/* ---------- 5. 记忆上次项目类型 ---------- */
{
  project.set('t2v');
  assert.equal(store.get('r2v-project-type'), 't2v');
  project.set('r2v');
  assert.equal(store.get('r2v-project-type'), 'r2v');
}

/* ---------- 6. 服务端护栏：R2V ingest 拒绝 T2V 内容 ---------- */
{
  assert.ok(py.includes('识别到 T2V 项目内容'), '服务端应有 T2V 路由护栏');
  assert.ok(/window\.R2VProject\??\.route/.test(html), '提交按钮必须调用真实路由函数');
  assert.ok(!html.includes("const advanced=window.r2vMode==='advanced';\n   const result"),
    '不得保留旧的只看 r2vMode 的提交分支');
}

console.log('mainflow route: 6 groups passed');
