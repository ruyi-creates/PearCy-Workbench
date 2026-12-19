/* 时间戳校验规则（浏览器端内核 + 独立高亮层）。
 *
 * 规则语义与 pilot/validate_timestamp_rules.py 的 timestamp_diagnostics 一致：
 *   - 匹配「第N秒」「第 N 秒」「第N.N秒」，记录 start/end/token/seconds。
 *   - duplicate：同一秒数再次出现。
 *   - reversed：当前秒数小于「此前最大秒数」，指向最大秒数对应的 token。
 *
 * 数据分层（对应 timestamp-validation-results.json 的 layer_isolation）：
 *   - 诊断只写进本模块自己的 overlay / 状态，不往 contenteditable 插任何节点。
 *   - 不设 color，只用 CSS 类（背景 / 波浪下划线）画高亮，故不进入
 *     R2VRichText.read() 的 runs，纯文本与富文本副本字节不变。
 *   - 开关只切 overlay 的可见性，绝不改 DOM 文本。
 */
(function (root) {
 'use strict';
 const EVENT_RE = /第\s*(\d+(?:\.\d+)?)\s*秒/g;
 const ID = 'r2v-ts-layer';

 function timestampDiagnostics(text) {
  const source = String(text == null ? '' : text);
  const events = [];
  let match;
  EVENT_RE.lastIndex = 0;
  while ((match = EVENT_RE.exec(source)) !== null) {
   events.push({seconds: Number(match[1]), start: match.index,
                end: match.index + match[0].length, token: match[0]});
  }
  const diagnostics = [];
  const seen = new Map();
  let maxSeconds = null;
  for (const event of events) {
   const seconds = event.seconds;
   let rule = null;
   let message = null;
   if (seen.has(seconds)) {
    rule = 'duplicate';
    message = '时间戳重复：' + event.token + ' 与前面出现的动作时间点相同';
   } else if (maxSeconds !== null && seconds < maxSeconds) {
    rule = 'reversed';
    message = '时间戳倒置：' + event.token + ' 早于前面已出现的 ' + seen.get(maxSeconds).token;
   }
   if (rule) {
    diagnostics.push({
     rule: rule, message: message, start: event.start, end: event.end,
     token: event.token,
     excerpt: source.slice(Math.max(0, event.start - 24), event.end + 24),
    });
   }
   seen.set(seconds, event);
   maxSeconds = maxSeconds === null ? seconds : Math.max(maxSeconds, seconds);
  }
  return {events: events, diagnostics: diagnostics};
 }

 /* ---- overlay：把纯文本偏移映射成 DOM Range，用 getClientRects 画高亮 ----
  * 诊断文本与 Range 必须使用同一套遍历：统一由 R2VRichText.flatten 产出
  * text + segments。独立运行时降级到等价的本地遍历（规则逐字一致）。*/
 function localFlatten(area) {
  let text = '';
  const segments = [];
  function append(value, source) {
   if (!value) return;
   const start = text.length;
   text += value;
   if (source) segments.push({start, end: text.length, ...source});
  }
  function visit(node) {
   if (node.nodeType === 3) {
    append(node.nodeValue, {node, nodeStart: 0, nodeEnd: node.nodeValue.length, virtual: false});
    return;
   }
   if (node.nodeType !== 1) return;
   if (node.tagName === 'BR') {
    append('\n', {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
    return;
   }
   if ((node.tagName === 'DIV' || node.tagName === 'P') && text && !text.endsWith('\n')) {
    append('\n', {node: null, nodeStart: 0, nodeEnd: 0, virtual: true});
    if (!node.textContent) return;
   }
   Array.from(node.childNodes || []).forEach(visit);
  }
  Array.from(area.childNodes || []).forEach(visit);
  return {text, segments};
 }

 function flattenArea(area) {
  const rich = root.R2VRichText;
  if (rich && typeof rich.flatten === 'function') return rich.flatten(area);
  return localFlatten(area);
 }

 function locate(segments, offset) {
  // 优先落在真实文本段；虚拟换行（<br>/div/p 边界）映射到最近文本节点边界。
  for (const seg of segments) {
   if (seg.virtual || !seg.node) continue;
   if (offset >= seg.start && offset <= seg.end)
    return {node: seg.node, offset: seg.nodeStart + (offset - seg.start)};
  }
  let nearest = null, distance = Infinity;
  for (const seg of segments) {
   if (seg.virtual || !seg.node) continue;
   const delta = Math.min(Math.abs(offset - seg.start), Math.abs(offset - seg.end));
   if (delta < distance) {
    distance = delta;
    nearest = {node: seg.node,
               offset: offset <= seg.start ? seg.nodeStart : seg.nodeEnd};
   }
  }
  return nearest;
 }

 function offsetToRange(area, start, end, flat) {
  const source = flat || flattenArea(area);
  const a = locate(source.segments, start);
  const b = locate(source.segments, end);
  if (!a || !b) return null;
  const range = root.document.createRange();
  try { range.setStart(a.node, a.offset); range.setEnd(b.node, b.offset); }
  catch (error) { return null; }
  return range;
 }

 function layerFor(area) {
  let layer = area.__r2vTsLayer;
  if (layer && layer.isConnected) return layer;
  layer = root.document.createElement('div');
  layer.id = ID;
  layer.setAttribute('aria-hidden', 'true');
  layer.style.cssText = 'position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:4';
  const parent = area.parentElement;
  if (parent) {
   if (getComputedStyle(parent).position === 'static') parent.style.position = 'relative';
   parent.append(layer);
  }
  area.__r2vTsLayer = layer;
  return layer;
 }

 function paint(area, diagnostics, flat) {
  const layer = layerFor(area);
  if (!layer.isConnected) return;
  const rects = [];
  for (const item of diagnostics) {
   const range = offsetToRange(area, item.start, item.end, flat);
   if (!range) continue;
   for (const rect of range.getClientRects()) {
    if (!rect.width || !rect.height) continue;
    rects.push({rect: rect, rule: item.rule});
   }
  }
  const hostRect = layer.getBoundingClientRect();
  const fragment = root.document.createDocumentFragment();
  for (const item of rects) {
   const box = root.document.createElement('span');
   box.className = 'r2v-ts-mark r2v-ts-' + item.rule;
   box.style.cssText = 'position:absolute;left:' + (item.rect.left - hostRect.left) + 'px;' +
    'top:' + (item.rect.top - hostRect.top) + 'px;width:' + item.rect.width + 'px;' +
    'height:' + item.rect.height + 'px;border-radius:2px';
   box.title = item.rule === 'duplicate' ? '时间戳重复' : '时间戳倒置';
   fragment.append(box);
  }
  layer.replaceChildren(fragment);
 }

 function clear(area) {
  const layer = area.__r2vTsLayer;
  if (layer) layer.replaceChildren();
 }

 /* ---- 栈：每个编辑器一份状态 ---- */
 const stacks = new Map();
 let enabled = true;
 try { enabled = root.localStorage?.getItem('r2v-ts-highlight') !== 'off'; } catch (error) { /* private */ }

 function stateOf(area) {
  let state = stacks.get(area);
  if (!state) {
   state = {result: {events: [], diagnostics: []}, timer: null, panel: null};
   stacks.set(area, state);
  }
  return state;
 }

 function activeText(area, flat) {
  // 只读 DOM 文本；绝不写回，也不设 color。
  // 与 offsetToRange 共用同一份 flatten，杜绝换行计数不一致（复核 P0-4）。
  return (flat || flattenArea(area)).text;
 }

 function refresh(area) {
  const state = stateOf(area);
  if (!enabled) { clear(area); return state.result; }
  const flat = flattenArea(area);
  const text = activeText(area, flat);
  state.result = timestampDiagnostics(text);
  state.flat = flat;
  paint(area, state.result.diagnostics, flat);
  renderPanel(area, state);
  return state.result;
 }

 function schedule(area) {
  const state = stateOf(area);
  clearTimeout(state.timer);
  state.timer = setTimeout(() => refresh(area), 120);
 }

 function renderPanel(area, state) {
  const panel = state.panel;
  if (!panel) return;
  const items = state.result.diagnostics;
  panel.replaceChildren();
  panel.hidden = !enabled || !items.length;
  if (!items.length) return;
  const title = root.document.createElement('div');
  title.className = 'r2v-ts-title';
  title.textContent = '时间戳校验：' + items.length + ' 处问题';
  panel.append(title);
  for (const item of items) {
   const line = root.document.createElement('button');
   line.type = 'button';
   line.className = 'r2v-ts-item r2v-ts-' + item.rule;
   line.textContent = item.message;
   line.title = item.excerpt;
   line.onclick = () => {
    const range = offsetToRange(area, item.start, item.end, state.flat);
    if (!range) return;
    const selection = root.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    area.focus({preventScroll: true});
   };
   panel.append(line);
  }
 }

 function mountPanel(area, host) {
  const state = stateOf(area);
  if (!host || state.panel) return;
  const panel = root.document.createElement('div');
  panel.className = 'r2v-ts-panel';
  panel.hidden = !enabled;
  host.append(panel);
  state.panel = panel;
 }

 function bind(area, options) {
  if (!area || area.__r2vTsBound) return;
  area.__r2vTsBound = true;
  options = options || {};
  mountPanel(area, options.panelHost || area.parentElement);
  const events = ['input', 'blur', 'scroll'];
  for (const name of events) {
   area.addEventListener(name, () => {
    if (name === 'scroll') { if (enabled) refresh(area); }
    else if (name === 'input') schedule(area);
    else if (enabled) schedule(area);
   }, name === 'scroll' ? {passive: true} : undefined);
  }
  root.addEventListener('resize', () => { if (enabled) schedule(area); });
  refresh(area);
 }

 function bindAll(selector, options) {
  const nodes = [...root.document.querySelectorAll(selector)];
  nodes.forEach(area => bind(area, options));
  return nodes.length;
 }

 function setEnabled(value) {
  enabled = !!value;
  try { root.localStorage?.setItem('r2v-ts-highlight', enabled ? 'on' : 'off'); } catch (error) { /* private */ }
  for (const [area, state] of stacks) {
   if (!enabled) { clear(area); if (state.panel) state.panel.hidden = true; }
   else { refresh(area); }
  }
  return enabled;
 }

 function toggle() { return setEnabled(!enabled); }
 function isEnabled() { return enabled; }
 function diagnostics(area) { return stateOf(area).result.diagnostics; }

 /* 复制层守卫：诊断文本绝不写进副本。返回一个只含正文与人工颜色的视图。 */
 function copyView(area, readResult) {
  return {text: String(readResult.text || ''), runs: (readResult.runs || []).map(run => ({
   text: run.text, color: run.color,
  }))};
 }

 root.R2VTimestampRules = {
  EVENT_RE: EVENT_RE, timestampDiagnostics: timestampDiagnostics,
  flattenArea: flattenArea, offsetToRange: offsetToRange,
  bind: bind, bindAll: bindAll, refresh: refresh, schedule: schedule,
  setEnabled: setEnabled, toggle: toggle, isEnabled: isEnabled,
  diagnostics: diagnostics, copyView: copyView,
 };
})(typeof globalThis !== 'undefined' ? globalThis : this);
