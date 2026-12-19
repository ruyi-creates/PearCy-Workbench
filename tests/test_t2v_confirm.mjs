/* 无表头 T2V 逐列确认：校验逻辑与 gate 行为（复核 T2V-01D）。
 * 直接执行真实 intake/t2v_confirm.js，断言：确认前不提交、错选/重复/缺列被拦、
 * 取消不建任务、有表头时不弹窗。
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(here, '..');
const src = fs.readFileSync(path.join(root, 'intake/t2v_confirm.js'), 'utf8');

class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.dataset = {};
    this.value = '';
    this.id = '';
    this.className = '';
    this.hidden = false;
    this._text = '';
    this.listeners = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = node => {
      for (const child of node.children || []) {
        if (matches(child, sel)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  set innerHTML(html) { this._html = html; this.children = parse(html); }
  get innerHTML() { return this._html || ''; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); }
}
function matches(node, sel) {
  if (sel.includes('[data-field]')) return 'field' in node.dataset;
  if (sel.startsWith('#')) return node.id === sel.slice(1);
  return false;
}
/* 只解析本模块会查询的元素：带 data-field 的 select、按钮和错误行。 */
function parse(html) {
  const out = [];
  for (const m of html.matchAll(/<select data-field="([^"]+)">([\s\S]*?)<\/select>/g)) {
    const node = new Node('select');
    node.dataset.field = m[1];
    const options = [...m[2].matchAll(/<option value="(\d*)"([^>]*)>/g)].map(o => ({
      value: o[1], disabled: /disabled/.test(o[2]),
    }));
    node.options = options;
    out.push(node);
  }
  for (const m of html.matchAll(/<button[^>]*id="([^"]+)"[^>]*>/g)) {
    const node = new Node('button');
    node.id = m[1];
    out.push(node);
  }
  for (const m of html.matchAll(/<div class="error-line" id="([^"]+)"/g)) {
    const node = new Node('div');
    node.id = m[1];
    out.push(node);
  }
  return out;
}

function makeContext(payload, options = {}) {
  const dialog = new Node('div');
  dialog.id = 'dialog';
  const registry = new Map([['dialog', dialog]]);
  const calls = {dialogs: [], submit: [], note: [], api: []};
  const doc = {
    getElementById: id => registry.get(id) ||
      dialog.querySelectorAll('#' + id)[0] || null,
    createElement: tag => new Node(tag),
    querySelectorAll: sel => {
      if (sel === '#dialog [data-field]') return dialog.querySelectorAll('[data-field]');
      return [];
    },
  };
  const ctx = {
    console, setTimeout, clearTimeout,
    document: doc,
    api: async (action, data) => {
      calls.api.push({action, data});
      if (options.apiError) throw new Error(options.apiError);
      return {message: JSON.stringify(payload)};
    },
    showDialog: (html, wire) => {
      dialog._html = html;
      dialog.children = parse(html);
      calls.dialogs.push(html);
      wire?.();
    },
    hideDialog: () => { dialog.hidden = true; },
    note: text => calls.note.push(text),
    r2vSubmit: options => { calls.submit.push(options); return Promise.resolve(); },
  };
  ctx.globalThis = ctx;
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  return {ctx, dialog, calls};
}

const COLUMNS = [
  {index: 0, label: '第1列', filled: 1, rows: 1, links: 0, long: false, head: 'raw-1', samples: ['raw-1']},
  {index: 1, label: '第2列', filled: 1, rows: 1, links: 0, long: false, head: 'SZ0001', samples: ['SZ0001']},
  {index: 2, label: '第3列', filled: 1, rows: 1, links: 1, long: false, head: 'https://x/a.mp4', samples: ['https://x/a.mp4']},
  {index: 3, label: '第4列', filled: 1, rows: 1, links: 0, long: false, head: '风格', samples: ['风格']},
  {index: 4, label: '第5列', filled: 1, rows: 1, links: 0, long: true, head: '长文正文……', samples: ['长文正文……']},
  {index: 5, label: '第6列', filled: 0, rows: 1, links: 0, long: false, head: '', samples: []},
];
const FIELDS = [
  {key: 'raw_id', label: '原始数据ID', group: 'base', required: false},
  {key: 'sample_id', label: '数据ID / 样本ID', group: 'base', required: false},
  {key: 'target', label: '视频地址', group: 'base', required: true},
  {key: 'v1_style', label: '风格特点', group: 'v1', required: false},
  {key: 'v2_tone', label: '基调', group: 'v2', required: false},
  {key: 'quality_opinion', label: '质检意见', group: 'extra', required: false},
];
const PAYLOAD = {kind: 'need_confirm', reason: '未识别到列名', columns: COLUMNS, fields: FIELDS, rows: 1};

function pick(dialog, mapping) {
  for (const select of dialog.querySelectorAll('[data-field]')) {
    select.value = mapping[select.dataset.field] === undefined ? '' : String(mapping[select.dataset.field]);
  }
}
function collect(ctx, dialog, mapping) {
  pick(dialog, mapping);
  return ctx.R2VT2VConfirm.collect(COLUMNS);
}

/* 1. gate：need_confirm 弹窗并接管，不提交 ingest。 */
{
  const {ctx, dialog, calls} = makeContext(PAYLOAD);
  const took = await ctx.R2VT2VConfirm.gate('1\t2\t3', '');
  assert.equal(took, true);
  assert.equal(calls.dialogs.length, 1, '必须打开逐列确认面板');
  assert.equal(calls.api.at(0).action, 't2v_preview', '只读预览动作（t2v_columns 为同义别名）');
  assert.equal(calls.submit.length, 0, '确认前不得提交 ingest');
  assert.ok(calls.dialogs[0].includes('确认列对应关系'));
  assert.ok(calls.dialogs[0].includes('第5列'), '每列都要展示真实内容预览');
  assert.ok(calls.dialogs[0].includes('<option value="5" disabled>'), '空列必须禁用');
}

/* 2. gate：有表头 / 接口异常都不弹窗，交回原流程。 */
{
  const ok = makeContext({...PAYLOAD, kind: 'header'});
  assert.equal(await ok.ctx.R2VT2VConfirm.gate('raw_id\t视频地址', ''), false);
  assert.equal(ok.calls.dialogs.length, 0);
  const broken = makeContext(PAYLOAD, {apiError: '列读取失败'});
  assert.equal(await broken.ctx.R2VT2VConfirm.gate('x', ''), false);
  assert.equal(broken.calls.dialogs.length, 0, '接口失败交给原流程报错，不弹半成品面板');
}

/* 3. 取消：不提交、原始输入不动（模块不碰 paste）。 */
{
  const {ctx, dialog, calls} = makeContext(PAYLOAD);
  await ctx.R2VT2VConfirm.gate('1\t2\t3', '');
  dialog.querySelector('#t2v-confirm-cancel').onclick();
  assert.equal(calls.submit.length, 0);
  assert.ok(calls.note.some(t => t.includes('输入内容原样保留')));
}

/* 4. 校验：缺必填、重复映射、错选视频列、错选 ID 列都要拦住。 */
{
  const {ctx, dialog} = makeContext(PAYLOAD);
  await ctx.R2VT2VConfirm.gate('1\t2\t3', '');
  assert.match(collect(ctx, dialog, {sample_id: 1, v1_style: 3}).error, /视频地址/);
  assert.match(collect(ctx, dialog, {target: 2, v1_style: 3}).error, /数据ID/);
  assert.match(collect(ctx, dialog, {sample_id: 1, target: 2}).error, /至少.*v1 或 v2/);
  assert.match(collect(ctx, dialog, {sample_id: 1, target: 2, v1_style: 2}).error,
    /同时指定|只能对应一个字段/);
  assert.match(collect(ctx, dialog, {sample_id: 1, target: 1, v1_style: 3}).error,
    /没有任何链接|被同时指定/);
  assert.match(collect(ctx, dialog, {sample_id: 4, target: 2, v1_style: 3}).error, /长文/);
}

/* 5. 合法映射：只提交用户选中的字段，不补任何猜测。 */
{
  const {ctx, dialog, calls} = makeContext(PAYLOAD);
  await ctx.R2VT2VConfirm.gate('1\t2\t3', '草稿');
  collect(ctx, dialog, {sample_id: 1, target: 2, v1_style: 3, v2_tone: 4});
  dialog.querySelector('#t2v-confirm-ok').onclick();
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.submit.length, 1);
  assert.equal(JSON.stringify(calls.submit[0].semanticColumns),
    JSON.stringify({sample_id: 1, target: 2, v1_style: 3, v2_tone: 4}));
  assert.equal(dialog.hidden, true, '提交后关闭面板');
}

/* 6. 静态接线：必须挂在真实提交链路上，且只对 T2V 生效。 */
{
  const html = fs.readFileSync(path.join(root, 'intake/review.html'), 'utf8');
  assert.ok(html.includes('R2VT2VConfirm'), 'review.html 必须调用确认模块');
  assert.ok(html.includes('semantic_columns'), '提交必须带 semantic_columns');
  assert.ok(/window\.r2vSubmit/.test(html), '确认后必须复用同一提交链路');
  assert.ok(html.includes('t2v_confirm.js'), '页面必须加载确认模块');
  const ui = fs.readFileSync(path.join(root, 'intake/review_ui.py'), 'utf8');
  assert.ok(ui.includes("action in ('t2v_columns','t2v_preview')"), '后端必须提供逐列确认接口');
  assert.ok(ui.includes("action=='t2v_columns'") === false, '同一实现不应留两份分支');
  assert.ok(ui.includes('semantic_columns=data.get'), 'ingest 必须接收显式列映射');
}

console.log('test_t2v_confirm: 6 groups PASS');
