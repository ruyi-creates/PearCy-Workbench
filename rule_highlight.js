/* §8.4/§8.5 规则高亮层：只改变显示，不进真实文稿 runs，不进复制结果。
 *
 * 设计要点（规格 §8.4）：
 * - 每条启用的规则在当前编辑器的纯文本上匹配，生成 {start,end,rule} 区间；
 * - 长规则优先、重叠匹配顺序确定（§8.5）；
 * - 高亮走独立 overlay，不改写 DOM、不改变 undo 历史、不进保存数据；
 * - 复制时 overlay 的所有效果均不出现，用户人工飘色完整保留；
 * - 点击高亮显示规则名称、原因和示例；
 * - 输入时 120ms 防抖，不每字符触发整篇重算。
 *
 * 与 timestamp_rules.js 共用 overlay 思路：纯文本偏移→DOM Range→getClientRects。
 */
(function (root) {
  'use strict';
  const doc = root.document;
  if (!doc) return;

  let allRules = [];
  let debounceTimer = null;
  let detailBox = null;
  const OVERLAY_ID = 'r2v-rule-overlay';

  /* 从后端拉规则列表，只保留启用的 */
  async function loadRules(project) {
    try {
      const rules = JSON.parse((await root.api('rule_list', {project: project || 't2v'})).message);
      allRules = (Array.isArray(rules) ? rules : []).filter(r => r.enabled);
    } catch (e) {
      allRules = [];
    }
    scheduleHighlight();
  }

  /* 匹配引擎：长规则优先、重叠顺序确定（§8.5）。
   * 返回 [{start, end, ruleId, ruleName, ruleLevel, ink, highlight, message}] */
  function matchRules(text, rules) {
    const hits = [];
    for (const rule of rules) {
      if (!rule.enabled || !rule.pattern) continue;
      if (rule.match === 'regex') {
        try {
          const re = new RegExp(rule.pattern, 'g');
          let m;
          while ((m = re.exec(text)) !== null) {
            if (m[0].length === 0) { re.lastIndex += 1; continue; }
            hits.push({start: m.index, end: m.index + m[0].length,
                       ruleId: rule.id, ruleName: rule.name,
                       ruleLevel: rule.level || 'warn',
                       ink: rule.ink || 'red',
                       highlight: rule.highlight || 'yellow',
                       message: rule.example_bad ? '错误示例：' + rule.example_bad : ''});
          }
        } catch (e) { /* 跳过坏正则 */ }
      } else {
        const needle = rule.pattern;
        let pos = 0;
        while (pos <= text.length - needle.length) {
          const idx = text.indexOf(needle, pos);
          if (idx < 0) break;
          hits.push({start: idx, end: idx + needle.length,
                     ruleId: rule.id, ruleName: rule.name,
                     ruleLevel: rule.level || 'warn',
                     ink: rule.ink || 'red',
                     highlight: rule.highlight || 'yellow',
                     message: rule.example_bad ? '错误示例：' + rule.example_bad : ''});
          pos = idx + Math.max(1, needle.length);
        }
      }
    }
    // 长优先 + 位置次序（重叠时保留较长匹配，同一位置保留先出现的）
    hits.sort((a, b) => {
      const lenA = a.end - a.start, lenB = b.end - b.start;
      if (a.start !== b.start) return a.start - b.start;
      return lenB - lenA;
    });
    // 去除被包含的短匹配：保留每个位置的最长匹配
    const accepted = [];
    for (const hit of hits) {
      const overlaps = accepted.some(a =>
        (hit.start < a.end && hit.end > a.start));
      if (!overlaps) accepted.push(hit);
    }
    return accepted;
  }

  /* 找到当前项目的编辑区：T2V 六栏 + R2V 整篇质检稿。
     机标/人标原稿只读对照不参与；按当前工作稿类型与字段过滤。 */
  function findAreas() {
    const areas = [];
    const quality = doc.getElementById('quality-page');
    if (quality && !quality.hidden && quality.getAttribute('contenteditable') !== 'false') {
      areas.push(quality);
    }
    for (const area of doc.querySelectorAll('#sections-doc .sec-input[data-sec]')) {
      if (area.hidden || area.closest('[hidden]')) continue;
      if (area.getAttribute('contenteditable') === 'false') continue;
      areas.push(area);
    }
    return areas;
  }

  /* 每个编辑器独立 overlay，不再用全局 ID（多编辑器 ID 冲突）。
     用 WeakMap 按 area 保存实例，避免 const overlay = overlay() 同名遮蔽。 */
  const overlays = new WeakMap();
  function overlayFor(area) {
    let el = overlays.get(area);
    if (el && el.isConnected) return el;
    el = doc.createElement('div');
    el.className = 'r2v-rule-overlay';
    el.setAttribute('data-rule-overlay', area.dataset.sec || area.id || '');
    el.setAttribute('aria-hidden', 'true');
    el.style.cssText = 'position:absolute;inset:0;pointer-events:none;z-index:5;overflow:hidden';
    overlays.set(area, el);
    return el;
  }

  /* 在编辑区上画高亮区间 */
  function paintArea(area, rules) {
    // 只清理本编辑器自己的 overlay，不碰其他编辑器
    const layer = overlayFor(area);
    layer.replaceChildren();
    if (!rules.length) return;

    const flat = root.R2VRichText?.flatten?.(area);
    if (!flat || !flat.text) return;

    const hits = matchRules(flat.text, rules);
    if (!hits.length) return;

    const parent = area.parentElement;
    if (parent) {
      if (root.getComputedStyle(parent).position === 'static') parent.style.position = 'relative';
      if (!layer.isConnected) parent.append(layer);
    }

    const areaRect = area.getBoundingClientRect();
    layer.style.width = area.offsetWidth + 'px';
    layer.style.height = area.offsetHeight + 'px';

    for (const hit of hits) {
      // 将偏移转为 DOM Range
      const range = offsetToRange(area, flat.segments, hit.start, hit.end);
      if (!range) continue;
      const rects = range.getClientRects();
      for (const rect of rects) {
        if (!rect.width || !rect.height) continue;
        const span = doc.createElement('div');
        span.style.cssText = 'position:absolute;pointer-events:auto;cursor:pointer;' +
          'border-bottom:2px solid ' + (hit.ruleLevel === 'error' ? '#e8542f' :
                                        hit.ruleLevel === 'warn' ? '#d83931' : '#8f959e') + ';' +
          'background:' + colorBg(hit.highlight) + '22;';
        span.style.left = (rect.left - areaRect.left) + 'px';
        span.style.top = (rect.top - areaRect.top) + 'px';
        span.style.width = rect.width + 'px';
        span.style.height = rect.height + 'px';
        span.dataset.ruleId = hit.ruleId;
        span.dataset.ruleName = hit.ruleName;
        span.dataset.ruleMessage = hit.message || '';
        span.title = hit.ruleName + (hit.message ? ' — ' + hit.message : '');
        span.addEventListener('click', e => {
          e.stopPropagation();
          showDetail(hit);
        });
        layer.append(span);
      }
    }
  }

  function colorBg(color) {
    const map = {black:'#1F2329',gray:'#8F959E',red:'#D83931',orange:'#DE7802',
                 yellow:'#DC9B04',green:'#2EA121',blue:'#245BDB',purple:'#6425D0'};
    return map[color] || '#DC9B04';
  }

  /* 纯文本偏移 → DOM Range */
  function offsetToRange(area, segments, start, end) {
    const range = doc.createRange();
    const atOffset = offset => {
      const seg = segments.find(s => offset >= s.start && offset < s.end && s.node);
      if (seg) return {node: seg.node, offset: offset - seg.start};
      return {node: area, offset: Math.min(offset, area.childNodes.length)};
    };
    const a = atOffset(start), b = atOffset(end);
    try {
      if (a.node.nodeType === Node.TEXT_NODE) range.setStart(a.node, a.offset);
      else range.setStart(area, Math.min(a.offset, area.childNodes.length));
      if (b.node.nodeType === Node.TEXT_NODE) range.setEnd(b.node, b.offset);
      else range.setEnd(area, Math.min(b.offset, area.childNodes.length));
    } catch (e) { return null; }
    return range;
  }

  /* 显示规则详情浮层 */
  function showDetail(hit) {
    hideDetail();
    detailBox = doc.createElement('div');
    detailBox.className = 'r2v-rule-detail';
    detailBox.style.cssText = 'position:fixed;z-index:9999;background:#1f2329;color:#fff;' +
      'padding:8px 12px;border-radius:6px;font-size:12px;max-width:320px;' +
      'box-shadow:0 4px 12px rgba(0,0,0,.3);pointer-events:auto;';
    detailBox.innerHTML =
      '<b>' + escapeHtml(hit.ruleName) + '</b>' +
      '<span style="margin-left:8px;opacity:.7">级别：' + hit.ruleLevel + '</span>' +
      (hit.message ? '<br><span style="opacity:.8">' + escapeHtml(hit.message) + '</span>' : '') +
      '<br><small style="opacity:.5">点击空白处关闭</small>';
    doc.body.append(detailBox);
    setTimeout(() => {
      doc.addEventListener('click', hideDetail, {once: true});
    }, 10);
  }
  function hideDetail() {
    if (detailBox) { detailBox.remove(); detailBox = null; }
  }
  function escapeHtml(value) {
    return String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  /* 带防抖的整篇高亮（§8.5） */
  function scheduleHighlight() {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(runHighlight, 120);
  }

  function runHighlight() {
    const areas = findAreas();
    for (const area of areas) paintArea(area, []);  // 先清干净，关闭/切题后不残留
    if (!areas.length) return;
    // 真实页面只暴露 r2vTask；顶层 const task 不挂 window。
    let owner = null;
    try { owner = typeof root.r2vTask === 'function' ? root.r2vTask() : null; } catch (_) {}
    if (!owner) { try { owner = typeof root.task === 'function' ? root.task() : null; } catch (_) {} }
    const project = owner?.project || 't2v';
    const template = owner?.template || '';
    const mode = typeof root.r2vDocMode === 'function' ? root.r2vDocMode() : 'sections';
    // 按生效范围过滤：项目 + 模板 + 当前工作稿类型 + 字段
    const docKey = mode === 'markc' ? 'quality' :
                   mode === 'sections' || mode === 'annotate' ? 'annotated' : 'machine';
    const applicable = allRules.filter(r =>
      r.enabled && r.project === project && (r.docs || []).includes(docKey) &&
      (!r.template || r.template === template));
    areas.forEach(area => {
      const whole = area.id === 'quality-page';
      const fieldName = whole ? '' : (area.dataset.sec || '');
      // 整篇稿逐字段规则都可能落在正文中，按字段名匹配交给文本引擎；
      // 六栏则只取本栏规则 + 声明为整篇的规则。
      const fieldRules = whole ? applicable : applicable.filter(r =>
        (r.fields || []).includes(fieldName) || (r.fields || []).includes('整篇'));
      paintArea(area, fieldRules);
    });
  }

  /* 对外 API */
  root.R2VRuleHighlight = {
    loadRules, scheduleHighlight, runHighlight,
    matchRules, hideDetail,
    get rules() { return allRules; },
  };

  /* 输入防抖：六栏与整篇质检稿都覆盖；输入法组词期间不重算 */
  doc.addEventListener('input', event => {
    const area = event.target;
    const inEditor = area?.closest?.('#sections-doc, #r2v-quality');
    if (inEditor && !event.isComposing && !area.dataset.composing && allRules.length) {
      scheduleHighlight();
    }
  }, true);
})(typeof globalThis !== 'undefined' ? globalThis : this);
