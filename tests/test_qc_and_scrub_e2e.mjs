// 端到端 DOM 回归测试：质检栏（R2V + T2V）改色/切页/撤销/粘贴/防覆盖 + 4 条进度条拖动听声（3a）+ ±1 秒快捷键 + 7 项回扫 Bug。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');

function makeNode(tag, attrs = {}) {
  const node = {
    nodeType: tag === '#text' ? 3 : 1,
    tagName: tag === '#text' ? undefined : tag.toUpperCase(),
    nodeValue: tag === '#text' ? (attrs.text || '') : null,
    childNodes: [],
    parentNode: null,
    parentElement: null,
    dataset: {},
    style: {
      _map: new Map(),
      color: '',
      setProperty(k, v) { this._map.set(k, v); },
      getPropertyValue(k) { return this._map.get(k) || ''; },
      removeProperty(k) { this._map.delete(k); },
    },
    attributes: new Map(),
    listeners: new Map(),
    classList: (() => {
      const set = new Set();
      return {
        add(...xs) { xs.forEach(x => set.add(x)); },
        remove(...xs) { xs.forEach(x => set.delete(x)); },
        toggle(x, force) {
          const on = force === undefined ? !set.has(x) : !!force;
          if (on) set.add(x); else set.delete(x);
          return on;
        },
        contains(x) { return set.has(x); },
      };
    })(),
    hidden: false,
    isConnected: true,
    isContentEditable: false,
    offsetWidth: 400,
    clientHeight: 200,
    scrollHeight: 200,
    scrollTop: 0,
    value: '',
    min: '0',
    max: '30',
    get id() { return this._id || ''; },
    set id(v) { this._id = v; },
    get className() { return this._cn || ''; },
    set className(v) {
      this._cn = String(v || '');
      for (const c of this._cn.split(/\s+/).filter(Boolean)) this.classList.add(c);
    },
    get children() { return this.childNodes.filter(c => c.nodeType === 1); },
    get textContent() {
      if (this.nodeType === 3) return this.nodeValue || '';
      return this.childNodes.map(c => c.textContent).join('');
    },
    set textContent(v) {
      this.childNodes = [];
      if (v !== '' && v != null) {
        const t = makeNode('#text', {text: String(v)});
        t.parentNode = this;
        t.parentElement = this;
        this.childNodes.push(t);
      }
    },
    get innerHTML() { return this.textContent; },
    set innerHTML(v) { this.textContent = v; },
    append(...items) {
      for (const it of items) {
        const n = typeof it === 'string' ? makeNode('#text', {text: it}) : it;
        if (!n) continue;
        if (n.parentNode) {
          const idx = n.parentNode.childNodes.indexOf(n);
          if (idx >= 0) n.parentNode.childNodes.splice(idx, 1);
        }
        n.parentNode = this;
        n.parentElement = this.nodeType === 1 ? this : this.parentElement;
        this.childNodes.push(n);
      }
    },
    prepend(...items) {
      for (const it of [...items].reverse()) {
        const n = typeof it === 'string' ? makeNode('#text', {text: it}) : it;
        if (!n) continue;
        if (n.parentNode) {
          const idx = n.parentNode.childNodes.indexOf(n);
          if (idx >= 0) n.parentNode.childNodes.splice(idx, 1);
        }
        n.parentNode = this;
        n.parentElement = this.nodeType === 1 ? this : this.parentElement;
        this.childNodes.unshift(n);
      }
    },
    replaceChildren(...items) {
      this.childNodes.forEach(c => { c.parentNode = null; c.parentElement = null; });
      this.childNodes = [];
      this.append(...items);
    },
    remove() {
      if (this.parentNode) {
        const idx = this.parentNode.childNodes.indexOf(this);
        if (idx >= 0) this.parentNode.childNodes.splice(idx, 1);
        this.parentNode = null;
        this.parentElement = null;
      }
    },
    contains(other) {
      let cur = other;
      while (cur) { if (cur === this) return true; cur = cur.parentNode; }
      return false;
    },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (cur.matches?.(sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    matches(sel) {
      if (!sel || this.nodeType !== 1) return false;
      return sel.split(',').some(part => {
        const s = part.trim();
        if (s.startsWith('#')) return this.id === s.slice(1);
        if (s.startsWith('.')) return this.classList.contains(s.slice(1));
        if (s.startsWith('[')) {
          const m = s.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);
          if (!m) return false;
          const attr = m[1];
          const val = attr.startsWith('data-')
            ? this.dataset[attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())]
            : this.attributes.get(attr);
          return m[2] === undefined ? val !== undefined : val === m[2];
        }
        return this.tagName === s.toUpperCase();
      });
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = n => {
        for (const c of n.childNodes) {
          if (c.nodeType === 1) {
            if (c.matches(sel)) out.push(c);
            walk(c);
          }
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    setAttribute(k, v) {
      this.attributes.set(k, String(v));
      if (k === 'id') this.id = String(v);
      if (k.startsWith('data-')) {
        this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v);
      }
    },
    getAttribute(k) { return this.attributes.get(k) ?? null; },
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = this.listeners.get(type);
      if (!list) return;
      const i = list.indexOf(fn);
      if (i >= 0) list.splice(i, 1);
    },
    dispatchEvent(ev) {
      ev.target = ev.target || this;
      ev.currentTarget = this;
      ev.preventDefault = ev.preventDefault || (() => { ev.defaultPrevented = true; });
      ev.stopPropagation = ev.stopPropagation || (() => {});
      for (const fn of [...(this.listeners.get(ev.type) || [])]) fn(ev);
      if (ev.bubbles && this.parentElement) this.parentElement.dispatchEvent(ev);
      return !ev.defaultPrevented;
    },
    focus() {},
    getClientRects() { return [{left: 0, top: 0, width: 100, height: 20, right: 100, bottom: 20}]; },
    getBoundingClientRect() { return {left: 0, top: 0, width: 300, height: 20, right: 300, bottom: 20}; },
    setPointerCapture() {},
    releasePointerCapture() {},
    hasPointerCapture() { return false; },
  };
  Object.assign(node, attrs);
  return node;
}

// ---------- 1. 质检栏（R2V & T2V）真实 DOM 改色 / 深浅色 ⌘Z 撤销 / 切页保留 / 符号折叠 ----------
{
  const body = makeNode('body');
  const host = makeNode('div', {id: 'section-color-tools'});
  const toggle = makeNode('button', {id: 'section-color-toggle'});
  const palette = makeNode('div', {id: 'section-color-palette', hidden: true});
  const grid = makeNode('div', {id: 'section-color-grid'});
  const custom = makeNode('form', {id: 'section-color-custom'});
  const copyTarget = makeNode('button', {id: 'section-copy-target'});
  const pairedHost = makeNode('div', {id: 'section-paired-tools'});
  for (const sym of ['【】', '（）', '<>', '{}', '《》']) {
    const b = makeNode('button');
    b.dataset.paired = sym;
    b.textContent = sym;
    pairedHost.append(b);
  }
  palette.append(grid, custom);
  host.append(toggle, copyTarget, palette, pairedHost);
  body.append(host);

  const area = makeNode('div', {id: 'quality-page', className: 'sec-input', isContentEditable: true});
  area.dataset.sec = '整篇质检稿';
  area.matches = sel => sel.includes('sec-input') || sel.includes('quality-page');
  const span = makeNode('span');
  span.dataset.sectionColor = '#D83931';
  span.style.color = '#D83931';
  span.textContent = '镜头切至近景';
  area.append(span);
  body.append(area);

  const doc = {
    body,
    documentElement: body,
    activeElement: area,
    createElement: tag => makeNode(tag),
    createTextNode: text => makeNode('#text', {text}),
    createRange: () => ({
      collapsed: false,
      startContainer: span.childNodes[0],
      startOffset: 0,
      endContainer: span.childNodes[0],
      endOffset: 6,
      cloneRange() { return {...this}; },
      selectNodeContents() {},
      setStart() {},
      setEnd() {},
      toString() { return span.textContent; },
    }),
    getElementById(id) { return body.querySelector('#' + id); },
    querySelector: sel => body.querySelector(sel),
    querySelectorAll: sel => body.querySelectorAll(sel),
    addEventListener: (t, fn) => body.addEventListener(t, fn),
    execCommand(cmd, _ui, val) {
      if (cmd === 'foreColor') {
        span.style.color = val;
        return true;
      }
      return true;
    },
  };
  const selection = {
    rangeCount: 1,
    isCollapsed: false,
    anchorNode: span.childNodes[0],
    focusNode: span.childNodes[0],
    getRangeAt: () => doc.createRange(),
    removeAllRanges() {},
    addRange() {},
  };
  const ctx = {
    window: {getSelection: () => selection, addEventListener: () => {}},
    document: doc,
    Event: class { constructor(type, opts = {}) { this.type = type; this.bubbles = !!opts.bubbles; } },
    CustomEvent: class { constructor(type, opts = {}) { this.type = type; this.detail = opts.detail; } },
    Node: {ELEMENT_NODE: 1, TEXT_NODE: 3},
    CSS: null,
    localStorage: {getItem: () => null, setItem: () => {}},
    queueMicrotask,
    setTimeout,
    clearTimeout,
    console,
  };
  ctx.globalThis = ctx;
  ctx.window.document = doc;
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'intake', 't2v_rich.js'), 'utf8'), ctx);

  const rich = ctx.R2VRichText;
  rich.bind(area);
  rich.bindToolbar(() => {});

  // 1a. 验证 5 颗成对符号已折叠进「符号 ▾」弹出层，同时保留全部 5 个符号和「补齐符号 / 清除空格」
  const pairToggle = doc.getElementById('section-paired-toggle');
  const pairPop = doc.getElementById('section-paired-popover');
  assert.ok(pairToggle && pairPop, '应生成「符号 ▾」触发钮与弹出层');
  assert.equal(pairPop.hidden, true, '符号弹出层默认收起');
  assert.equal(pairPop.querySelectorAll('[data-paired]').length, 5, '弹出层应包含全部 5 颗成对符号');
  assert.equal(pairedHost.querySelectorAll('[data-manuscript-action]').length, 2, '补齐符号与清除空格保持常驻可见');

  // 1b. 选区改色 -> style.color 与 dataset.sectionColor 同步，读出 runs 与切换重绘后颜色不回黑
  rich.applyColor(area, '#245BDB');
  assert.equal(span.dataset.sectionColor, 'blue', 'applyColor 必须同步更新 dataset.sectionColor');
  const readAfterColor = rich.read(area);
  assert.equal(readAfterColor.runs[0].color, 'blue', 'read() 必须读出最新蓝色而非旧色/黑色');
  // 模拟切走再切回重绘
  rich.write(area, readAfterColor.text, readAfterColor.runs);
  const reread = rich.read(area);
  assert.equal(reread.runs[0].color, 'blue', '切页重绘后蓝色必须 100% 保留');

  // 1c. 模拟 ⌘Z 撤销：浏览器只回滚 style.color，触发 historyUndo input 后 dataset.sectionColor 必须同步回滚
  const redrawnSpan = area.querySelector('span');
  redrawnSpan.style.color = '#D83931';
  area.dispatchEvent({type: 'input', inputType: 'historyUndo', bubbles: true});
  assert.equal(redrawnSpan.dataset.sectionColor, 'red', '⌘Z 撤销后深色模式 dataset.sectionColor 不得残留旧色');
  assert.equal(rich.read(area).runs[0].color, 'red', '⌘Z 撤销后序列化颜色应与视觉完全一致');

  // 1d. 嵌套子标签（<b> / <span> 无显式色）必须继承父节点颜色，绝不能重置为 black
  const nestedSpan = makeNode('span');
  nestedSpan.style.color = '#2EA121';
  const bold = makeNode('b');
  bold.textContent = '加粗绿字';
  nestedSpan.append(bold);
  const nestedFlat = rich.flattenFrom([nestedSpan], area);
  assert.equal(nestedFlat.runs[0].color, 'green', '嵌套 <b> 子节点必须继承父节点绿色');
  assert.equal(nestedFlat.text, '加粗绿字');

  // 1e. 单色块内部选区 ⌘C：range.cloneContents() 只返回纯 #text，必须从 commonAncestorContainer 继承外层颜色
  const redTextNode = redrawnSpan.childNodes[0];
  selection.anchorNode = redTextNode;
  selection.focusNode = redTextNode;
  selection.getRangeAt = () => ({
    collapsed: false,
    commonAncestorContainer: redTextNode,
    cloneContents() {
      const frag = makeNode('div');
      frag.append(makeNode('#text', {text: '切至近景'}));
      return frag;
    },
  });
  const clipOut = {};
  body.dispatchEvent({
    type: 'copy',
    clipboardData: { setData(k, v) { clipOut[k] = v; } },
  });
  assert.equal(clipOut['text/plain'], '切至近景');
  assert.ok(clipOut['text/html'] && clipOut['text/html'].includes('#D83931'),
    '单色块内部选区 ⌘C 必须保留外层红色 #D83931，不得洗黑: ' + clipOut['text/html']);
}

// ---------- 2. 时间戳校验面板无异常自动收起 ----------
{
  const body = makeNode('body');
  const area = makeNode('div', {id: 'quality-page'});
  area.textContent = '第1秒人物转身，第3秒走出门外。';
  body.append(area);
  const doc = {
    body,
    createElement: tag => makeNode(tag),
    createDocumentFragment: () => makeNode('div'),
    createRange: () => ({setStart() {}, setEnd() {}, getClientRects: () => []}),
    querySelectorAll: sel => body.querySelectorAll(sel),
  };
  const ctx = {
    document: doc,
    getComputedStyle: () => ({position: 'relative'}),
    addEventListener: () => {},
    localStorage: {getItem: () => null, setItem: () => {}},
    setTimeout,
    clearTimeout,
    console,
  };
  ctx.globalThis = ctx;
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'intake', 'timestamp_rules.js'), 'utf8'), ctx);
  ctx.R2VTimestampRules.bind(area, {panelHost: body});
  const panel = body.querySelector('.r2v-ts-panel');
  assert.ok(panel, '时间戳面板应挂载');
  assert.equal(panel.hidden, true, '0 处问题时时间戳面板必须自动隐藏，不占文稿高度');
  area.textContent = '第3秒转身，第1秒走出门外。';
  ctx.R2VTimestampRules.refresh(area);
  assert.equal(panel.hidden, false, '出现倒置时间戳问题时面板应自动展开');
}

// ---------- 3. 放大预览 ±1 秒快捷键 + 进度条拖动听声与 3a 松手恢复播放态 ----------
{
  const body = makeNode('body');
  const stage = makeNode('div', {id: 'target-stage'});
  let playCalls = 0, pauseCalls = 0;
  const video = makeNode('video');
  video.duration = 20;
  video.currentTime = 5;
  video.paused = false;
  video.ended = false;
  video.playbackRate = 1;
  video.play = () => { playCalls++; video.paused = false; return Promise.resolve(); };
  video.pause = () => { pauseCalls++; video.paused = true; };
  stage.append(video);
  body.append(stage);

  const doc = {
    body,
    documentElement: body,
    fullscreenElement: null,
    createElement: tag => makeNode(tag),
    getElementById: id => body.querySelector('#' + id),
    querySelector: sel => body.querySelector(sel),
    querySelectorAll: sel => body.querySelectorAll(sel),
    addEventListener: (t, fn) => body.addEventListener(t, fn),
  };
  const ctx = {
    document: doc,
    window: {addEventListener: () => {}},
    performance: {now: () => Date.now()},
    requestAnimationFrame: fn => { fn(); return 1; },
    cancelAnimationFrame: () => {},
    setTimeout,
    clearTimeout,
    console,
  };
  ctx.globalThis = ctx;
  ctx.window.document = doc;
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'intake', 'immersive_preview.js'), 'utf8'), ctx);
  ctx.R2VImmersivePreview.bind();
  ctx.R2VImmersivePreview.toggle();

  // 3a. Retire Alt arrows, Shift + ArrowRight (+0.5s), Q / E (-1s / +1s)
  body.dispatchEvent({type: 'keydown', key: 'ArrowRight', altKey: true, target: body});
  assert.equal(video.currentTime, 5, 'Alt+→ 不跳转');
  body.dispatchEvent({type: 'keydown', key: 'ArrowLeft', altKey: true, target: body});
  assert.equal(video.currentTime, 5, 'Alt+← 不跳转');
  body.dispatchEvent({type: 'keydown', key: 'ArrowRight', shiftKey: true, target: body});
  assert.equal(video.currentTime, 5.5, 'Shift+→ 应保留前进 0.5 秒');
  body.dispatchEvent({type: 'keydown', key: 'e', target: body});
  assert.equal(video.currentTime, 6.5, 'E 键应前进 1 秒');
  body.dispatchEvent({type: 'keydown', key: 'q', target: body});
  assert.equal(video.currentTime, 5.5, 'Q 键应回退 1 秒');

  // 3b. 拖动进度条时不断音播放，松手按 3a 恢复状态
  const range = body.querySelector('.r2v-media-range');
  assert.ok(range, '放大预览进度条应存在');
  // 场景 A：按下前正在播放 -> 拖动期间保持播放不暂停，松手继续播放
  video.paused = false;
  pauseCalls = 0;
  range.dispatchEvent({type: 'pointerdown'});
  assert.equal(pauseCalls, 0, '拖动进度条时不得强制暂停静音');
  range.value = '10';
  range.dispatchEvent({type: 'input'});
  assert.equal(video.currentTime, 10);
  range.dispatchEvent({type: 'pointerup'});
  video.dispatchEvent({type: 'seeked'});
  assert.equal(video.paused, false, '3a：按下前在播放，松手 seeked 后应干净复位并继续播放');

  // 场景 B：按下前是暂停态 -> 拖动期间播放听声，松手恢复暂停
  video.paused = true;
  playCalls = 0;
  range.dispatchEvent({type: 'pointerdown'});
  assert.ok(playCalls >= 1, '按下前暂停时拖动也应启动听声播放');
  range.value = '12';
  range.dispatchEvent({type: 'input'});
  range.dispatchEvent({type: 'pointerup'});
  assert.equal(video.paused, true, '3a：按下前是暂停态，松手后应恢复暂停');
}

// ---------- 4. 静态源码守卫：确认 7 项回扫 Bug 与视频区/文稿区重构全部到位 ----------
{
  const clientJs = fs.readFileSync(path.join(ROOT, 'intake', 'client.js'), 'utf8');
  const perfJs = fs.readFileSync(path.join(ROOT, 'intake', 'r2v_perf.js'), 'utf8');
  const t2vJs = fs.readFileSync(path.join(ROOT, 'intake', 't2v.js'), 'utf8');
  const refMgmtJs = fs.readFileSync(path.join(ROOT, 'intake', 'reference_management.js'), 'utf8');
  const qualityJs = fs.readFileSync(path.join(ROOT, 'intake', 'r2v_quality.js'), 'utf8');
  const reviewHtml = fs.readFileSync(path.join(ROOT, 'intake', 'review.html'), 'utf8');

  assert.ok(clientJs.includes("dataset.swappingProxy = '1'"), 'Bug1: swapVideoToProxy 应有 swappingProxy 锁');
  assert.ok(clientJs.includes('transport-seek-track'), '视频区主进度条应独占一行');
  assert.ok(clientJs.includes('speed-cycle-btn'), '1a: 视频区应使用单颗循环倍速钮');
  assert.ok(clientJs.includes("$('reference-controls').hidden=!timed"), '静态图片应隐藏 #reference-controls');
  assert.ok(clientJs.includes('scheduleAudibleSeek'), '3a: bindScrubber 应实现拖动听声节流');
  assert.ok(perfJs.includes('freshSelected') && perfJs.includes('pearcy-page-change'), 'Bug2: r2v_perf 应同步 selected 并监听切页');
  assert.ok(t2vJs.includes('busyEditing') && t2vJs.includes('document.activeElement === area'), 'Bug3: T2V 六栏应保护正在编辑的焦点');
  assert.ok(refMgmtJs.includes('R2VMediaTools?.referenceMenu'), 'Bug5: 参考卡右键菜单应合并而非覆盖');
  assert.ok(qualityJs.includes('clearTimeout(recoveryTimers.get(id))'), 'Bug6: r2v_quality 落盘成功应清理 recoveryTimers');
  assert.ok(reviewHtml.includes('const step=e.shiftKey?.5:window.pearFrame'), '2 方案 2: 审核台应保留 Shift±0.5s 并按帧间隔微调');
  assert.ok(!reviewHtml.includes("box.id = 'pc-pf-stepper'"), '文稿区应移除重复的第二套校对步进器');
}

console.log('test_qc_and_scrub_e2e.mjs: ALL 4 E2E GROUPS PASSED');
process.exit(0);
