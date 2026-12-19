// 统一媒体预览器行为测试：DOM mock 执行真实脚本，覆盖图片/视频、缩放拖动与节流。
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const src = fs.readFileSync(new URL('../intake/immersive_preview.js', import.meta.url), 'utf8');

function element(tag) {
  const classes = new Set();
  const node = {
    tagName: tag.toUpperCase(), children: [], style: {}, dataset: {}, hidden: false,
    listeners: {}, parentNode: null, nextSibling: null, textContent: '',
    classList: {
      add(...c) { c.forEach(x => classes.add(x)); },
      remove(...c) { c.forEach(x => classes.delete(x)); },
      contains(c) { return classes.has(c); },
    },
    append(...nodes) {
      for (const child of nodes) {
        if (child.parentNode) {
          child.parentNode.children = child.parentNode.children.filter(c => c !== child);
        }
        child.parentNode = node;
        if (node.children.length) node.children.at(-1).nextSibling = child;
        node.children.push(child);
      }
    },
    replaceChildren(...nodes) {
      for (const child of [...node.children]) {
        if (child.parentNode === node) child.parentNode = null;
      }
      node.children = [];
      node.append(...nodes);
    },
    insertBefore(child, before) {
      const index = before ? node.children.indexOf(before) : -1;
      node.children.splice(index < 0 ? node.children.length : index, 0, child);
      child.parentNode = node;
    },
    addEventListener(type, fn) { (node.listeners[type] ||= []).push(fn); },
    removeEventListener(type, fn) {
      const list = node.listeners[type] || [];
      const index = list.indexOf(fn);
      if (index >= 0) list.splice(index, 1);
    },
    fire(type, event = {}) { for (const fn of node.listeners[type] || []) fn(event); },
    setAttribute(key, value) { node[key] = value; },
    removeAttribute(key) { delete node[key]; },
    querySelector(sel) {
      if (sel === 'video') return node.children.find(c => c.tagName === 'VIDEO') || null;
      if (sel === 'video,img') return node.children.find(c => ['VIDEO', 'IMG'].includes(c.tagName)) || null;
      return null;
    },
    closest() { return null; },
    getBoundingClientRect() { return {left:0,top:0,width:1000,height:600}; },
    setPointerCapture() {},
  };
  return node;
}

function env() {
  const listeners = {};
  const timers = [];
  const body = element('body');
  const video = element('video');
  video.src = 'https://x.test/target.mp4';
  const stage = element('div');
  stage.id = 'target-stage';
  stage.append(video);
  const expand = element('button');
  expand.id = 'expand';
  const imageLayer = element('div');
  imageLayer.id = 'image-layer';
  const document = {
    body, fullscreenElement: null,
    elements: {expand, 'target-stage': stage, 'image-layer': imageLayer},
    getElementById(id) { return document.elements[id] || null; },
    createElement(tag) {
      const node = element(tag);
      node.requestFullscreen = function () { document.fullscreenElement = this; return Promise.resolve(); };
      Object.defineProperty(node, 'id', {
        get() { return node._id || ''; },
        set(value) { node._id = value; document.elements[value] = node; },
      });
      return node;
    },
    querySelector(sel) { return sel === '.review-media' ? document.elements.media || null : null; },
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    fire(type, event = {}) { for (const fn of listeners[type] || []) fn(event); },
    exitFullscreen() { document.fullscreenElement = null; return Promise.resolve(); },
  };
  document.elements.media = element('div');
  document.elements.media.requestFullscreen = function () {
    document.fullscreenElement = this;
    return Promise.resolve();
  };
  let now = 1000;
  const context = {
    document,
    performance: {now: () => now},
    requestAnimationFrame: fn => fn(),
    Event: class { constructor(t) { this.type = t; } },
    addEventListener() {}, dispatchEvent() {},
    setTimeout(fn) { timers.push(fn); return timers.length; },
    clearTimeout() {}, console, globalThis: null,
  };
  context.globalThis = context;
  vm.runInNewContext(src, context);
  context.R2VImmersivePreview.bind();
  return {
    api: context.R2VImmersivePreview, body, video, stage, expand, listeners,
    document, timers, viewer: () => document.elements['r2v-media-viewer'],
    advance(ms) { now += ms; },
  };
}

// 目标视频：原节点移入内容层，页面进入沉浸态，6 个内容操作按钮。
{
  const e = env();
  e.api.enter();
  const view = e.viewer();
  assert.ok(e.body.classList.contains('immersive-preview'));
  assert.equal(view.hidden, false);
  assert.equal(view._content.children[0], e.video);
  assert.equal(view._content.children[0].parentNode, view._content);
  assert.equal(view.children.length, 3); // 画布 + 工具条 + 关闭按钮
  assert.equal(e.expand.textContent, '关闭预览');
}

// 适应/填充/缩放/拖动/重置只改内容层。
{
  const e = env();
  e.api.enter();
  const view = e.viewer();
  e.api.setMode('fill');
  assert.equal(view.dataset.fit, 'fill');
  assert.equal(e.video.style.objectFit, 'cover');
  e.api.zoom(1.25);
  assert.match(view._content.style.transform, /scale\(1\.25\)/);
  view._canvas.fire('pointerdown', {button: 0, clientX: 10, clientY: 10, pointerId: 1});
  view._canvas.fire('pointermove', {clientX: 30, clientY: 25, pointerId:1, preventDefault(){}});
  assert.match(view._content.style.transform, /translate\(20px,15px\)/);
  view._canvas.fire('pointerup', {pointerId:1});
  e.api.reset();
  assert.equal(view.dataset.fit, 'fit');
  assert.equal(view._content.style.transform, 'translate(0px,0px) scale(1)');
  assert.equal(e.video.style.objectFit, 'contain');
}

// 参考图片：预览层新建大图节点，不动原缩略图。
{
  const e = env();
  const img = element('img');
  img.src = 'https://x.test/ref.png';
  img.alt = '参考图片';
  e.stage.append(img);
  e.api.open(img, '参考图片');
  const view = e.viewer();
  assert.equal(view._content.children[0].src, img.src);
  assert.equal(img.parentNode, e.stage);
  e.api.close();
  assert.equal(img.parentNode, e.stage);
}

// 退出后视频回到原位置，进度节点和监听器仍可用。
{
  const e = env();
  e.api.enter();
  e.document.fullscreenElement = null;
  e.listeners.keydown.forEach(fn => fn({key: 'Escape', isComposing: false,
    preventDefault() {}, target: null}));
  assert.ok(!e.body.classList.contains('immersive-preview'));
  assert.equal(e.video.parentNode, e.stage);
  assert.equal(e.viewer().hidden, true);
}

// pointermove 节流：90ms 内的重复移动不重复触发样式刷新。
{
  const e = env();
  e.api.enter();
  e.api.hideControls();
  let added = 0;
  const originalAdd = e.body.classList.add.bind(e.body.classList);
  e.body.classList.add = (...c) => { if (c.includes('immersive-controls')) added++; originalAdd(...c); };
  e.document.fire('pointermove', {});
  e.document.fire('pointermove', {});
  assert.equal(added, 1);
  e.advance(100);
  e.api.hideControls();
  e.document.fire('pointermove', {});
  assert.equal(added, 2);
}

// 系统全屏落在预览器容器，而不是视频本身。
{
  const e = env();
  await e.api.toggleFullscreen();
  assert.equal(e.document.fullscreenElement, e.viewer());
  await e.api.toggleFullscreen();
  assert.equal(e.document.fullscreenElement, null);
}

// 退出后媒体监听必须清干净，否则反复放大/关闭会累积回调（复核 §2 要求）。
{
  const e = env();
  e.api.enter();
  const progressEvents = ['timeupdate', 'durationchange', 'loadedmetadata', 'seeked', 'play', 'pause'];
  const attached = progressEvents.reduce((n, name) => n + (e.video.listeners[name] || []).length, 0);
  assert.ok(attached >= progressEvents.length,
    '进入放大后应挂上进度事件，实际 ' + attached);
  e.api.close();
  const left = progressEvents.reduce((n, name) => n + (e.video.listeners[name] || []).length, 0);
  assert.equal(left, 0, '退出后仍残留 ' + left + ' 个进度监听');
}

// 目标视频不显示参考导航；参考素材才显示上一项/下一项。
{
  const e = env();
  e.api.open(e.video, '目标视频', {kind: 'target'});
  const view = e.viewer();
  assert.equal(view._prev.hidden, true);
  assert.equal(view._next.hidden, true);
  assert.equal(view._back.hidden, true);
  e.api.close();
}

// 收起/展开只改底栏形态，不关闭预览。
{
  const e = env();
  e.api.enter();
  e.api.setCollapsed(true);
  const view = e.viewer();
  assert.equal(view.dataset.collapsed, '1');
  assert.equal(view._fold.textContent, '展开');
  assert.equal(view.hidden, false);
  e.api.setCollapsed(false);
  assert.equal(view.dataset.collapsed, '0');
  assert.equal(view._fold.textContent, '收起');
}

// 20 次连续开关：监听器只绑定一次，视频回到原位，控制条不残留。
{
  const e = env();
  const before = Object.values(e.listeners).reduce((n, list) => n + list.length, 0);
  for (let i = 0; i < 20; i++) {
    e.api.enter();
    e.api.zoom(1.25);
    e.api.close();
  }
  const after = Object.values(e.listeners).reduce((n, list) => n + list.length, 0);
  assert.equal(after, before, '重复开关不得累积监听器');
  assert.equal(e.video.parentNode, e.stage);
  assert.ok(!e.body.classList.contains('immersive-controls'));
  assert.equal(e.viewer().hidden, true);
}

console.log('10 unified preview groups passed');
