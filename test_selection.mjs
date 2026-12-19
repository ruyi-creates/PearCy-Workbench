// 文本框选区语义测试（规格 §4.4）：用最小 DOM mock 真正执行 insertText/paste。
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const src = fs.readFileSync(new URL('../intake/t2v_rich.js', import.meta.url), 'utf8');

function makeEnv(initialText) {
  const state = { text: initialText, start: 0, end: 0, execLog: [], focused: false, history: [] };
  const area = {
    nodeType: 1, tagName: 'DIV', childNodes: [], dataset: {}, isConnected: true,
    style: { color: 'rgb(46, 161, 33)' },
    addEventListener(type, fn) { (this._handlers ||= {})[type] = fn; },
    dispatchEvent() {},
    focus() { state.focused = true; },
    contains(node) { return node === area || node._area === area; },
    querySelectorAll() { return []; },
  };
  const textNode = { nodeType: 3, nodeValue: initialText, _area: area };
  area.childNodes.push(textNode);

  class Range {
    constructor(s, e) { this.start = s; this.end = e; }
    cloneRange() { return new Range(this.start, this.end); }
    deleteContents() { state.text = state.text.slice(0, this.start) + state.text.slice(this.end); this.end = this.start; }
    insertNode(node) { state.text = state.text.slice(0, this.start) + node.nodeValue + state.text.slice(this.end); this.end = this.start + node.nodeValue.length; }
    setStartAfter(node) { this.start = this.end; }
    collapse() { this.end = this.start; }
  }
  const selection = {
    rangeCount: 0, anchorNode: null, focusNode: null, _range: null,
    getRangeAt() { return this._range; },
    removeAllRanges() { this.rangeCount = 0; this._range = null; },
    addRange(r) { this.rangeCount = 1; this._range = r; this.anchorNode = textNode; this.focusNode = textNode; },
  };
  const document = {
    activeElement: null,
    createTextNode(v) { return { nodeType: 3, nodeValue: v }; },
    createElement() { return { nodeType: 1, style: {}, dataset: {}, append() {}, setAttribute() {} }; },
    createRange() { return new Range(0, 0); },
    addEventListener() {},
    getElementById() { return null; },
    execCommand(cmd, _ui, value) {
      state.execLog.push([cmd, value]);
      if (cmd === 'insertText') {
        const r = selection._range || new Range(state.start, state.end);
        const t = String(value ?? '');
        state.history.push(state.text);
        state.text = state.text.slice(0, r.start) + t + state.text.slice(r.end);
        r.end = r.start + t.length;
        r.start = r.end; // 原生插入后光标折叠到新文本末尾
        return true;
      }
      if (cmd === 'undo') {
        if (state.history.length) state.text = state.history.pop();
        return true;
      }
      return true;
    },
  };
  const context = {
    console, document,
    window: { getSelection: () => selection, addEventListener() {} },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    localStorage: { getItem: () => null, setItem() {} },
    Event: class { constructor(t) { this.type = t; } },
    globalThis: null,
  };
  context.globalThis = context;
  vm.runInNewContext(src, context);
  context.R2VRichText.bind(area);
  return { state, area, selection, textNode, Range, document, api: context.R2VRichText };
}

function select(env, s, e) {
  env.selection.addRange(new env.Range(s, e));
  // saveSelection 由 selectionchange 触发；这里直接调 paste 前的保存路径
}

// 用例 1：原文【我好】，复制【你好】，选中【我好】粘贴 → 【你好】
{
  const env = makeEnv('我好');
  select(env, 0, 2);
  env.area._handlers.paste({ preventDefault() {}, clipboardData: { getData: () => '你好' } });
  assert.equal(env.state.text, '你好', '用例1：有选区应替换');
  assert.ok(!env.state.execLog.some(([c]) => c === 'foreColor'), '粘贴前不得执行 foreColor');
}

// 用例 2：原文【我今天很好】，选中【很好】粘贴【你好】 → 【我今天你好】
{
  const env = makeEnv('我今天很好');
  select(env, 3, 5);
  env.area._handlers.paste({ preventDefault() {}, clipboardData: { getData: () => '你好' } });
  assert.equal(env.state.text, '我今天你好', '用例2：选区替换，前文保留');
}

// 用例 3：光标在末尾无选区，粘贴【你好】 → 【我好你好】
{
  const env = makeEnv('我好');
  select(env, 2, 2);
  env.area._handlers.paste({ preventDefault() {}, clipboardData: { getData: () => '你好' } });
  assert.equal(env.state.text, '我好你好', '用例3：无选区在光标处插入');
}

// 用例 4：粘贴/替换只调用一次 insertText（对应一次撤销）
{
  const env = makeEnv('我好');
  select(env, 0, 2);
  env.area._handlers.paste({ preventDefault() {}, clipboardData: { getData: () => '你好' } });
  const inserts = env.state.execLog.filter(([c]) => c === 'insertText');
  assert.equal(inserts.length, 1, '一次粘贴只调用一次 insertText');
}

// 用例 5：复制/应用颜色后再粘贴，仍替换原选区。
{
  const env = makeEnv('我好');
  select(env, 0, 2);
  env.api.applyColor(env.area, 'red');
  env.area._handlers.paste({ preventDefault() {}, clipboardData: { getData: () => '你好' } });
  assert.equal(env.state.text, '你好', '颜色操作后仍替换选区');
}

// 全选 + 连续粘贴 + 一次撤销。
{
  const env = makeEnv('我好');
  select(env, 0, 2);
  const paste = text => env.area._handlers.paste({ preventDefault() {}, clipboardData: { getData: () => text } });
  paste('你');
  paste('好');
  assert.equal(env.state.text, '你好', '连续粘贴应在新生成的光标处继续');
  env.document.execCommand('undo');
  assert.equal(env.state.text, '你', '一次撤销只撤销最近一次粘贴');
}

// 跨文本框粘贴遵守目标框选区。
{
  const source = makeEnv('来源你好');
  const target = makeEnv('目标我好');
  select(source, 2, 4);
  select(target, 2, 4);
  target.area._handlers.paste({ preventDefault() {}, clipboardData: { getData: () => '你好' } });
  assert.equal(target.state.text, '目标你好');
  assert.equal(source.state.text, '来源你好', '源文本框不被修改');
}

// 中文输入法组合期间的 Enter 不被自定义处理拦截。
{
  const env = makeEnv('我好');
  let prevented = false;
  env.area._handlers.keydown({ key: 'Enter', isComposing: true, preventDefault() { prevented = true; } });
  assert.equal(prevented, false);
  assert.equal(env.state.text, '我好');
}

console.log('8 selection groups passed');
