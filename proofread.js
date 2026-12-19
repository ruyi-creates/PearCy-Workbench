/* PearCy 4.9.0 智能校对前端层。
 *
 * 独立显示层：每个编辑器一份 layer，绝不向 contenteditable 插节点，
 * 因此系统高亮与人工飘色 runs 完全独立，复制/存档不受影响。
 * 诊断结果来自后端 proofread_check（纯本地计算），前端只负责映射与交互。
 *
 * 关键约束（4.9.0 复查后修正）：
 * - 当前题只能走 review.html 暴露的 r2vTask()；顶层 const task 不挂 window。
 * - 输入后必须重新诊断，不能只重画旧结果；切换题目/项目/稿件角色同样重算。
 * - 异步返回按「请求序号 + 题目 + 文档版本」丢弃过期结果。
 * - R2V 整篇稿的字段局部偏移必须换算成整篇偏移，否则定位与高亮全错。
 * - 批量改写走 runs 感知事务，保留人工颜色，并提供一次撤销。
 */
(function (root) {
  'use strict';
  const doc = root.document;
  if (!doc) return;

  const LEVEL_STYLE = {
    serious: {cls: 'pf-serious', label: '确定错误', title: '确定错误：结构或时序可判定的问题'},
    format: {cls: 'pf-format', label: '格式问题', title: '格式问题：按项目模板可确定的改动'},
    review: {cls: 'pf-review', label: '待核对', title: '待核对：缺证据或规则冲突，不自动判错'},
    info: {cls: 'pf-info', label: '关联定位', title: '关联定位：供人工复核，不作为错误'},
  };
  const LAYER_ATTR = 'data-pf-layer';
  const T2V_FIELDS = ['基调', '场景', '主体', '画面元素', '总结', '自然指令'];
  const R2V_FIELDS = ['任务类型', '提示', '参考关系标签', '视觉标签', '听觉标签', '输入描述'];
  /* 编号指向的统一识别：素材（图片/视频/音频）有实际文件，其余是文本实体（主体/场景/造型/字幕）。
     悬停只对素材出预览，单击联动对全部编号都生效。允许 `<主体 1>` 这类带空格的写法。 */
  const TOKEN_RE = /<(主体|场景|图片|视频|音频|造型|字幕)(\s*)(\d+)>/g;
  const ASSET_ROLE = {'图片': 'image', '视频': 'video', '音频': 'audio'};

  let enabled = true;
  let latest = null;              // 最近一次统一诊断结果
  let activeIndex = -1;           // 当前定位项
  let signature = '';             // 题目 + 字段内容，用于跳过重复请求
  let requestSeq = 0;             // 只接受最新一次请求的返回
  let timer = null;
  let composing = false;
  let detailBox = null;
  let hoverBox = null;
  let ruleSettings = {builtin: [], custom: []};
  let undoStack = [];             // 批量改写的一次撤销快照
  let undoArmed = false;
  try { enabled = root.localStorage?.getItem('pf-highlight') !== 'off'; } catch (_) {}

  /* ---------- 当前题：只认真实访问器 ---------- */
  function currentTask() {
    if (typeof root.r2vTask === 'function') {
      try { const value = root.r2vTask(); if (value) return value; } catch (_) {}
    }
    if (typeof root.task === 'function') {
      try { const value = root.task(); if (value) return value; } catch (_) {}
    }
    return null;
  }

  function docMode() {
    try { return typeof root.r2vDocMode === 'function' ? root.r2vDocMode() : 'sections'; }
    catch (_) { return 'sections'; }
  }

  function currentRole(owner) {
    const project = owner?.project === 'r2v' ? 'r2v' : 't2v';
    if (project === 'r2v') {
      const mode = docMode();
      return mode === 'quality' || mode === 'quality_opinion' ? 'quality' : 'machine';
    }
    const mode = docMode();
    return mode === 'markc' ? 'quality' : 'annotated';
  }

  /* ---------- 编辑器发现：T2V 六栏 + R2V 整篇质检稿 ---------- */
  function findAreas() {
    const areas = [];
    const quality = doc.getElementById('quality-page');
    if (quality && !quality.hidden && !quality.closest('[hidden]')) areas.push(quality);
    for (const area of doc.querySelectorAll('#sections-doc .sec-input[data-sec]')) {
      if (area.hidden || area.closest('[hidden]')) continue;
      areas.push(area);
    }
    return areas;
  }

  function fieldOf(area) {
    if (!area) return '';
    if (area.id === 'quality-page') return '整篇';
    return area.dataset.sec || '';
  }

  function isReadOnly(area) {
    if (!area) return true;
    if (area.getAttribute('contenteditable') === 'false') return true;
    return !!area.dataset.readonly;
  }

  /* ---------- 整篇稿章节偏移：字段局部 → 整篇 ---------- */
  function sectionLayout(text) {
    const list = [];
    const re = /^##[ \t]*([^\n#]+)\r?\n?/gm;
    let match;
    while ((match = re.exec(text))) {
      list.push({name: match[1].trim(), headerStart: match.index,
                 bodyStart: match.index + match[0].length});
    }
    for (let index = 0; index < list.length; index += 1) {
      list[index].bodyEnd = index + 1 < list.length ? list[index + 1].headerStart : text.length;
    }
    return list;
  }

  function wholeArea() {
    return findAreas().find(area => fieldOf(area) === '整篇') || null;
  }

  /* 把「字段局部偏移」换算成该编辑器内的纯文本偏移。 */
  function resolveOffset(field, start, end) {
    const direct = findAreas().find(area => fieldOf(area) === field);
    if (direct) return {area: direct, start, end};
    const whole = wholeArea();
    if (!whole) return null;
    const layout = sectionLayout(flatten(whole).text);
    const section = layout.find(item => item.name === field);
    if (!section) return null;
    const limit = Math.max(0, section.bodyEnd - section.bodyStart);
    return {area: whole,
            start: section.bodyStart + Math.min(Math.max(0, start), limit),
            end: section.bodyStart + Math.min(Math.max(0, end), limit)};
  }

  /* ---------- UTF-16 / 码点偏移转换 ---------- */
  function cpToUtf16(text, cpOffset) {
    let units = 0, points = 0;
    for (const char of text) {
      if (points >= cpOffset) break;
      units += char.length;   // 代理对占 2 个 UTF-16 单元
      points += 1;
    }
    return units;
  }

  function flatten(area) {
    return root.R2VRichText?.flatten?.(area) ||
      root.R2VTimestampRules?.flattenArea?.(area) || {text: area.textContent || '', segments: []};
  }

  function locateOffset(flat, cpStart, cpEnd) {
    const text = flat.text || '';
    const utf16Start = cpToUtf16(text, cpStart);
    const utf16End = cpToUtf16(text, cpEnd);
    const segments = flat.segments || [];
    const findNode = offset => {
      const segment = segments.find(seg => offset >= seg.start && offset <= seg.end && seg.node);
      if (segment) return {node: segment.node, offset: Math.min(segment.node.length || 0,
        segment.nodeStart + (offset - segment.start))};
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
    };
    const a = findNode(utf16Start), b = findNode(utf16End);
    if (!a || !b) return null;
    try {
      const range = doc.createRange();
      range.setStart(a.node, a.offset);
      range.setEnd(b.node, b.offset);
      return range;
    } catch (_) { return null; }
  }

  /* ---------- 每编辑器独立 layer ---------- */
  function layerFor(area) {
    let layer = area.__pfLayer;
    if (layer && layer.isConnected) return layer;
    layer = doc.createElement('div');
    layer.setAttribute(LAYER_ATTR, '1');
    layer.setAttribute('aria-hidden', 'true');
    layer.style.cssText = 'position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:6';
    const parent = area.parentElement;
    if (parent) {
      if (root.getComputedStyle(parent).position === 'static') parent.style.position = 'relative';
      parent.append(layer);
    }
    area.__pfLayer = layer;
    return layer;
  }

  function clearArea(area) {
    if (area?.__pfLayer) area.__pfLayer.replaceChildren();
    if (area?.__pfBadges) { area.__pfBadges.remove(); area.__pfBadges = null; }
  }

  function clearAll() {
    for (const area of findAreas()) clearArea(area);
    hideDetail();
    hideHover();
  }

  /* 长文只绘制可视范围内的矩形，避免逐键全量重排。 */
  function paint(area, items) {
    const layer = layerFor(area);
    if (!layer.isConnected) return;
    const flat = flatten(area);
    const host = layer.getBoundingClientRect();
    const visibleTop = host.top - 80;
    const visibleBottom = host.bottom + 80;
    const fragment = doc.createDocumentFragment();
    for (const item of items) {
      const positions = item.locations || [{start: item.start, end: item.end}];
      for (const position of positions) {
        const range = locateOffset(flat, position.start, position.end);
        if (!range) continue;
        for (const rect of range.getClientRects()) {
          if (!rect.width || !rect.height) continue;
          if (rect.bottom < visibleTop || rect.top > visibleBottom) continue;
          const style = LEVEL_STYLE[item.level] || LEVEL_STYLE.review;
          const mark = doc.createElement('span');
          mark.className = 'pf-mark ' + style.cls;
          mark.style.cssText = 'position:absolute;left:' + (rect.left - host.left) + 'px;' +
            'top:' + (rect.top - host.top) + 'px;width:' + rect.width + 'px;' +
            'height:' + rect.height + 'px';
          mark.dataset.pfId = item.id;
          mark.title = style.label + '：' + item.reason +
            (item.fix ? ' 建议：' + item.fix : '');
          fragment.append(mark);
        }
      }
    }
    layer.replaceChildren(fragment);
  }

  function render() {
    updateBadge();
    if (!enabled || !latest) { clearAll(); return; }
    const findings = latest.findings || [];
    for (const area of findAreas()) {
      const field = fieldOf(area);
      let items;
      if (field === '整篇') {
        // 整篇稿：字段局部偏移必须换算成整篇偏移，否则标错位置。
        const layout = sectionLayout(flatten(area).text);
        items = [];
        for (const item of findings) {
          const section = layout.find(entry => entry.name === item.field);
          if (!section && item.field) continue;
          const base = section ? section.bodyStart : 0;
          const positions = (item.locations || [{start: item.start, end: item.end}]).map(pos => ({
            start: base + pos.start, end: base + pos.end,
          }));
          items.push({...item, locations: positions, start: positions[0].start, end: positions[0].end});
        }
      } else {
        items = findings.filter(item => !item.field || item.field === field);
      }
      paint(area, items);
    }
    updateLengthBadges();
  }

  /* 输入后必须重新诊断：只重画旧结果会残留过期问题、漏报新问题。 */
  function schedule() {
    if (composing) return;   // 输入法组词期间暂停重算
    clearTimeout(timer);
    timer = setTimeout(() => { refresh(); }, 200);
  }

  /* ---------- 紧凑入口与问题数 ---------- */
  function mountBar() {
    if (doc.getElementById('pf-bar')) return;
    // 审核台文稿核对标题栏常驻，校对入口必须在这里可见；
    // #t2v-controls 只在六栏编辑态显示，不能作为唯一挂载点。
    const host = doc.querySelector('.review-doc .phead') ||
      doc.querySelector('#t2v-controls .t2v-meta') || doc.body;
    const bar = doc.createElement('div');
    bar.id = 'pf-bar';
    bar.className = 'pf-bar';
    bar.innerHTML =
      '<button type="button" id="pf-count" class="pf-count" title="打开问题清单">校对 0</button>' +
      '<button type="button" id="pf-prev" class="pf-btn" title="上一个问题">‹</button>' +
      '<button type="button" id="pf-next" class="pf-btn" title="下一个问题">›</button>' +
      '<button type="button" id="pf-toggle" class="pf-btn" title="显示/隐藏校对标记（不停用检查）">标记</button>' +
      '<button type="button" id="pf-rules" class="pf-btn" title="规则管理">规则</button>';
    host.append(bar);
    const toggleButton = doc.getElementById('pf-toggle');
    toggleButton.onclick = () => {
      const next = !enabled;
      setEnabled(next);
      toggleButton.textContent = next ? '标记' : '标记关';
      toggleButton.setAttribute('aria-pressed', String(next));
      toggleButton.classList.toggle('pf-off', !next);
      root.note?.(next ? '已开启校对标记（不影响稿件颜色与复制）' : '已隐藏全部校对标记；检查仍在进行');
    };
    doc.getElementById('pf-count').onclick = () => openList();
    doc.getElementById('pf-prev').onclick = () => step(-1);
    doc.getElementById('pf-next').onclick = () => step(1);
    doc.getElementById('pf-rules').onclick = () => root.R2VRuleManager?.open?.();
    const status = doc.getElementById('pf-toggle');
    status.textContent = enabled ? '标记' : '标记关';
    status.setAttribute('aria-pressed', String(enabled));
    status.classList.toggle('pf-off', !enabled);
  }

  function applyEnabled() {
    // 统一总开关：一处关闭即隐藏全部诊断显示（本题校对标记、旧规则高亮、时间戳标记），
    // 但检查本身不停，复制前复查仍按最新内容执行。
    doc.body.classList.toggle('pf-marks-off', !enabled);
    if (!enabled) clearAll();
  }

  function setEnabled(value) {
    enabled = !!value;
    try { root.localStorage?.setItem('pf-highlight', enabled ? 'on' : 'off'); } catch (_) {}
    applyEnabled();
    if (enabled) { render(); root.R2VRuleHighlight?.scheduleHighlight?.(); }
    return enabled;
  }

  function updateBadge() {
    const badge = doc.getElementById('pf-count');
    if (!badge) return;
    if (!latest) { badge.textContent = '校对 …'; return; }
    const findings = latest.findings || [];
    const serious = findings.filter(item => item.level === 'serious').length;
    badge.textContent = '校对 ' + findings.length + (serious ? '（错' + serious + '）' : '');
    badge.classList.toggle('pf-has-error', serious > 0);
    badge.title = findings.length
      ? '静态预检发现 ' + findings.length + ' 项；语义与音画事实仍需人工核对'
      : '静态预检通过；语义与音画事实仍需人工核对';
  }

  function step(direction) {
    const findings = latest?.findings || [];
    if (!findings.length) { root.note?.('当前没有校对问题'); return; }
    activeIndex = (activeIndex + direction + findings.length) % findings.length;
    focusFinding(findings[activeIndex]);
  }

  function focusFinding(item) {
    if (!item) return;
    const position = (item.locations || [{start: item.start, end: item.end}])[0];
    let target = resolveOffset(item.field, position.start, position.end);
    if (!target) {
      const areas = findAreas();
      const fallback = areas[0];
      if (!fallback) { root.note?.(item.reason); return; }
      target = {area: fallback, start: position.start, end: position.end};
    }
    const flat = flatten(target.area);
    const range = locateOffset(flat, target.start, target.end);
    if (range) {
      // 必须先聚焦再设选区：contenteditable 聚焦会重置选区，顺序反了会看不到选中。
      target.area.focus?.({preventScroll: true});
      const selection = root.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      const node = range.startContainer.nodeType === 1
        ? range.startContainer : range.startContainer.parentElement;
      node?.scrollIntoView?.({block: 'nearest', behavior: 'smooth'});
      // 时间类问题点开后直接定位并暂停，不用再手动拖进度条。
      if (String(item.rule_id || '').startsWith('PF-TIME')) {
        const seconds = String(range.toString()).match(/\d+(?:\.\d+)?/);
        if (seconds) seekToSeconds(Number(seconds[0]));
      }
    }
    showDetail(item);
    root.note?.((LEVEL_STYLE[item.level] || LEVEL_STYLE.review).label + '：' + item.reason);
  }

  function showDetail(item, anchor) {
    hideDetail();
    if (!item) return;
    const style = LEVEL_STYLE[item.level] || LEVEL_STYLE.review;
    detailBox = doc.createElement('div');
    detailBox.className = 'pf-detail';
    detailBox.innerHTML =
      '<div class="pf-detail-title">' + style.label + ' · ' + escapeHtml(item.field || '整篇') + '</div>' +
      '<div>' + escapeHtml(item.reason) + '</div>' +
      (item.fix ? '<div class="pf-detail-fix">建议：' + escapeHtml(item.fix) + '</div>' : '') +
      '<div class="pf-detail-hint">' + escapeHtml(style.title) + '；点击正文可关闭</div>';
    doc.body.append(detailBox);
    if (anchor?.getBoundingClientRect) {
      const rect = anchor.getBoundingClientRect();
      detailBox.style.left = Math.max(8, Math.min(rect.left, root.innerWidth - 290)) + 'px';
      detailBox.style.top = (rect.bottom + 6) + 'px';
    } else {
      detailBox.style.left = '24px';
      detailBox.style.top = (root.innerHeight - 150) + 'px';
    }
    setTimeout(() => doc.addEventListener('pointerdown', hideDetail, {once: true}), 0);
  }

  function hideDetail() {
    if (detailBox) { detailBox.remove(); detailBox = null; }
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function openList() {
    const findings = latest?.findings || [];
    const summary = latest
      ? (findings.length
        ? '静态预检发现 ' + findings.length + ' 项（其中确定错误 ' +
          findings.filter(item => item.level === 'serious').length + ' 项）。'
        : '本次静态预检通过，未发现问题。') + '语义与音画事实仍需人工核对。'
      : '尚无可显示的诊断结果，请先在稿件中点击或将光标放入要检查的字段。';
    const html =
      '<h3 style="margin:0 0 8px;font-size:15px">校对问题（静态预检）</h3>' +
      '<p class="pf-preflight-note">' + escapeHtml(summary) + '</p>' +
      '<div id="pf-list" class="pf-list">' +
      (findings.length ? findings.map((item, index) =>
        '<button type="button" class="pf-list-item ' + (LEVEL_STYLE[item.level]?.cls || '') +
        '" data-index="' + index + '"><b>' + (LEVEL_STYLE[item.level]?.label || item.level) +
        '</b> · ' + escapeHtml(item.field || '整篇') + '：' + escapeHtml(item.reason) + '</button>'
      ).join('') : '<p class="pf-empty">没有需要处理的问题。</p>') +
      '</div>' +
      '<div class="pf-list-foot"><button type="button" id="pf-renumber-open">批量改号…</button>' +
      '<button type="button" id="pf-format-preview">整理格式预览</button>' +
      '<button type="button" id="pf-list-close">关闭</button></div>';
    root.showDialog?.(html, () => {
      doc.querySelectorAll('.pf-list-item').forEach(button => {
        button.onclick = () => {
          activeIndex = Number(button.dataset.index);
          focusFinding(findings[activeIndex]);
        };
      });
      doc.getElementById('pf-list-close').onclick = () => root.hideDialog?.();
      doc.getElementById('pf-format-preview').onclick = () => formatPreview();
      doc.getElementById('pf-renumber-open').onclick = () => openRenumber();
    });
  }

  /* ---------- 批量改号：用户入口 + 颜色安全应用 ---------- */
  function openRenumber() {
    const html =
      '<h3 style="margin:0 0 8px;font-size:15px">批量改号</h3>' +
      '<p class="pf-preflight-note">只改有效定义与引用；台词、字幕字面与素材映射不改，' +
      '人工颜色逐段保留，可一次撤销。</p>' +
      '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">' +
      '<label style="font-size:12px">类型<select id="pf-rn-type" style="padding:5px 6px;border:1px solid #d8dee8;border-radius:4px">' +
      ['主体', '场景', '图片', '视频', '音频', '造型'].map(name =>
        '<option value="' + name + '">' + name + '</option>').join('') +
      '</select></label>' +
      '<label style="font-size:12px">原编号<input id="pf-rn-old" type="number" min="1" value="1" style="width:64px;padding:5px 6px;border:1px solid #d8dee8;border-radius:4px"></label>' +
      '<label style="font-size:12px">改为<input id="pf-rn-new" type="number" min="1" value="2" style="width:64px;padding:5px 6px;border:1px solid #d8dee8;border-radius:4px"></label>' +
      '</div>' +
      '<div class="pf-list-foot"><button type="button" id="pf-rn-preview">预览改号</button>' +
      '<button type="button" id="pf-rn-cancel">取消</button></div>';
    root.showDialog?.(html, () => {
      doc.getElementById('pf-rn-cancel').onclick = () => root.hideDialog?.();
      doc.getElementById('pf-rn-preview').onclick = () => {
        const type = doc.getElementById('pf-rn-type').value;
        const oldNum = Number(doc.getElementById('pf-rn-old').value);
        const newNum = Number(doc.getElementById('pf-rn-new').value);
        renumber(type, oldNum, newNum);
      };
    });
  }

  function renumber(type, oldNum, newNum) {
    root.api('proofread_renumber', {fields: collectFields(),
      type, old: oldNum, new: newNum}).then(result => {
      const preview = JSON.parse(result.message || '{}');
      if (!preview.ok) { root.showDialog?.('<h3>批量改号</h3><p>' +
        escapeHtml(preview.reason || '改号存在冲突，未修改') + '</p>'); return; }
      if (!preview.edits.length) {
        root.showDialog?.('<h3>批量改号</h3><p>当前稿中没有 &lt;' + escapeHtml(type) + oldNum +
          '&gt; 的有效定义或引用。</p>'); return;
      }
      const html = '<h3 style="margin:0 0 8px;font-size:15px">批量改号预览</h3>' +
        '<p class="pf-preflight-note">将 <code>&lt;' + escapeHtml(type) + oldNum + '&gt;</code> 改为 ' +
        '<code>&lt;' + escapeHtml(type) + newNum + '&gt;</code>，共 ' + preview.edits.length +
        ' 处（' + preview.edits.filter(edit => edit.definition).length + ' 处定义）。' +
        '台词、字幕字面与素材映射不改，人工颜色保留，可一次撤销。</p>' +
        '<div class="pf-list">' + preview.edits.map(edit =>
          '<div class="pf-list-item">' + escapeHtml(edit.field) + '：' +
          escapeHtml(edit.from) + ' → ' + escapeHtml(edit.to) + '</div>').join('') + '</div>' +
        '<div class="pf-list-foot"><button type="button" id="pf-apply-renumber">确认改号</button>' +
        '<button type="button" id="pf-cancel-renumber">取消</button></div>';
      root.showDialog?.(html, () => {
        doc.getElementById('pf-cancel-renumber').onclick = () => root.hideDialog?.();
        doc.getElementById('pf-apply-renumber').onclick = () => {
          applyEdits(preview.edits.map(edit => ({...edit, reason: '批量改号'})));
          root.hideDialog?.();
        };
      });
    }).catch(error => root.note?.('改号预览失败：' + error.message));
  }

  /* ---------- 格式整理预览 ---------- */
  function formatPreview() {
    const fields = collectFields();
    root.api('proofread_format_preview', {fields, findings: latest?.findings || []})
      .then(result => {
        const edits = JSON.parse(result.message || '{}').edits || [];
        if (!edits.length) { root.note?.('没有可唯一确定的格式改动'); return; }
        const html = '<h3 style="margin:0 0 8px;font-size:15px">整理格式预览（可逐项取消）</h3>' +
          edits.map((edit, index) =>
            '<label class="pf-edit"><input type="checkbox" checked data-index="' + index + '">' +
            escapeHtml(edit.field) + '：' + escapeHtml(edit.reason) +
            ' <code>' + escapeHtml(edit.from) + ' → ' + escapeHtml(edit.to) + '</code></label>'
          ).join('') +
          '<div class="pf-list-foot"><button type="button" id="pf-apply-format">只应用勾选项</button>' +
          '<button type="button" id="pf-cancel-format">取消</button></div>';
        root.showDialog?.(html, () => {
          doc.getElementById('pf-cancel-format').onclick = () => root.hideDialog?.();
          doc.getElementById('pf-apply-format').onclick = () => {
            const chosen = [...doc.querySelectorAll('.pf-edit input:checked')]
              .map(node => edits[Number(node.dataset.index)]);
            applyEdits(chosen);
            root.hideDialog?.();
          };
        });
      })
      .catch(error => root.note?.('格式预览失败：' + error.message));
  }

  /* ---------- runs 感知的编辑事务：保留人工颜色 + 一次撤销 ---------- */
  function snapshot(area) {
    const flat = root.R2VRichText?.read?.(area);
    if (!flat) return null;
    return {area, text: flat.text, runs: flat.runs.map(run => ({text: run.text, color: run.color}))};
  }

  function restore(snapshotItem) {
    if (!snapshotItem) return;
    const {area, text, runs} = snapshotItem;
    if (!area?.isConnected) return;
    if (root.R2VRichText?.write) root.R2VRichText.write(area, text, runs);
    else area.textContent = text;
  }

  function applyRunsEdits(area, edits) {
    const flat = root.R2VRichText?.read?.(area) || {text: area.textContent || '', runs: []};
    const text = flat.text || '';
    const colors = new Array(text.length).fill('black');
    let cursor = 0;
    const runs = flat.runs || [];
    if (runs.length) {
      for (const run of runs) {
        for (let index = 0; index < run.text.length; index += 1) {
          if (cursor + index < colors.length) colors[cursor + index] = run.color || 'black';
        }
        cursor += run.text.length;
      }
    }
    let chars = Array.from(text).map((char, index) => ({char, color: colors[index] || 'black'}));
    const ordered = [...edits].sort((a, b) => b.start - a.start);
    for (const edit of ordered) {
      const start = Math.max(0, Math.min(edit.start, chars.length));
      const end = Math.max(start, Math.min(edit.end, chars.length));
      const inherited = start < chars.length ? chars[start].color
        : (chars.length ? chars[chars.length - 1].color : 'black');
      const replacement = Array.from(String(edit.to)).map(char => ({char, color: inherited}));
      chars = chars.slice(0, start).concat(replacement, chars.slice(end));
    }
    const nextRuns = [];
    for (const item of chars) {
      const last = nextRuns[nextRuns.length - 1];
      if (last && last.color === item.color) last.text += item.char;
      else nextRuns.push({text: item.char, color: item.color});
    }
    const nextText = chars.map(item => item.char).join('');
    if (root.R2VRichText?.write) root.R2VRichText.write(area, nextText, nextRuns);
    else area.textContent = nextText;
    return nextText;
  }

  function applyEdits(edits) {
    if (!edits.length) return 0;
    const byArea = new Map();
    for (const edit of edits) {
      const target = resolveOffset(edit.field, edit.start, edit.end);
      if (!target) continue;
      if (!byArea.has(target.area)) byArea.set(target.area, []);
      byArea.get(target.area).push({start: target.start, end: target.end, to: edit.to});
    }
    if (!byArea.size) { root.note?.('未找到可应用的字段位置，未改动稿件'); return 0; }
    const snapshots = [];
    let applied = 0;
    for (const [area, areaEdits] of byArea) {
      snapshots.push(snapshot(area));
      applyRunsEdits(area, areaEdits);
      applied += areaEdits.length;
      area.dispatchEvent(new Event('input', {bubbles: true}));
    }
    undoStack = snapshots.filter(Boolean);
    undoArmed = true;
    root.note?.('已应用 ' + applied + ' 项改动，人工颜色保留；⌘Z / Ctrl+Z 可一次撤销');
    refresh({force: true});
    return applied;
  }

  function undoBatch() {
    if (!undoArmed || !undoStack.length) return false;
    for (const item of undoStack) restore(item);
    undoStack = [];
    undoArmed = false;
    root.note?.('已撤销本次批量改动');
    refresh({force: true});
    return true;
  }

  /* ---------- 悬停素材 / 单击联动：按鼠标实际指向的编号取命中 ---------- */
  function tokenAtPoint(area, x, y) {
    let node = null, offset = 0;
    const caretRange = doc.caretRangeFromPoint?.(x, y);
    if (caretRange && area.contains(caretRange.startContainer)) {
      node = caretRange.startContainer;
      offset = caretRange.startOffset;
    } else if (doc.caretPositionFromPoint) {
      const position = doc.caretPositionFromPoint(x, y);
      if (position && area.contains(position.offsetNode)) {
        node = position.offsetNode;
        offset = position.offset;
      }
    }
    if (!node) return null;
    const before = doc.createRange();
    before.selectNodeContents(area);
    try { before.setEnd(node, offset); } catch (_) { return null; }
    const caret = before.toString().length;
    const text = flatten(area).text;
    TOKEN_RE.lastIndex = 0;
    let match;
    while ((match = TOKEN_RE.exec(text))) {
      if (caret >= match.index && caret <= match.index + match[0].length) {
        const term = match[1];
        return {term, index: match[3], token: match[0],
                role: ASSET_ROLE[term] || null, kind: ASSET_ROLE[term] ? 'asset' : 'entity'};
      }
    }
    return null;
  }

  function assetList(owner) {
    return (owner?.assets || []).map(asset => ({
      role: asset.role, index: asset.index, label: asset.label, url: asset.url,
      ready: asset.ready, status: asset.status,
    }));
  }

  function attachHover(area) {
    if (area.__pfHoverBound) return;
    area.__pfHoverBound = true;
    area.addEventListener('pointermove', event => {
      const hit = tokenAtPoint(area, event.clientX, event.clientY);
      // 悬停只负责素材预览；主体/场景/造型/字幕等文本编号不弹框，避免遮挡编辑。
      if (!hit || hit.kind !== 'asset') { hideHover(); return; }
      const owner = currentTask();
      const asset = assetList(owner).find(item =>
        item.role === hit.role && String(item.index) === String(hit.index));
      if (!asset) {
        showText(hit.token + ' 不在当前题素材清单', event.clientX, event.clientY);
        return;
      }
      showHover(asset, event.clientX, event.clientY);
    });
    area.addEventListener('pointerleave', hideHover);
  }

  function showText(text, x, y) {
    hideHover();
    hoverBox = doc.createElement('div');
    hoverBox.className = 'pf-hover';
    const label = doc.createElement('div');
    label.textContent = text;
    hoverBox.append(label);
    doc.body.append(hoverBox);
    hoverBox.style.left = Math.min(x + 14, root.innerWidth - 220) + 'px';
    hoverBox.style.top = Math.min(y + 14, root.innerHeight - 120) + 'px';
  }

  function showHover(asset, x, y) {
    hideHover();
    hoverBox = doc.createElement('div');
    hoverBox.className = 'pf-hover';
    const label = doc.createElement('div');
    label.textContent = asset.label || (asset.role + asset.index);
    hoverBox.append(label);
    if (asset.role === 'image' && asset.url) {
      const image = doc.createElement('img');
      image.src = asset.url;
      image.alt = label.textContent;
      hoverBox.append(image);
    } else if (asset.role === 'video' && asset.url) {
      const video = doc.createElement('video');
      video.src = asset.url;
      video.muted = true;
      video.preload = 'metadata';
      video.onloadedmetadata = () => {
        try { video.currentTime = Math.min(0.1, video.duration || 0); } catch (_) {}
      };
      hoverBox.append(video);
    } else {
      const state = doc.createElement('div');
      state.textContent = '编号 ' + asset.index + ' · 状态 ' +
        (asset.status || (asset.ready ? '已就绪' : '未就绪'));
      hoverBox.append(state);
    }
    doc.body.append(hoverBox);
    hoverBox.style.left = Math.min(x + 14, root.innerWidth - 220) + 'px';
    hoverBox.style.top = Math.min(y + 14, root.innerHeight - 170) + 'px';
  }

  function hideHover() {
    if (hoverBox) { hoverBox.remove(); hoverBox = null; }
  }

  /* ---------- 编号单击联动：跳定义 / 临时标出全部同编号 ---------- */
  function attachNumberJump(area) {
    if (area.__pfJumpBound) return;
    area.__pfJumpBound = true;
    area.addEventListener('click', event => {
      // 拖动选择或已有选区时不抢点击
      const selection = root.getSelection();
      if (selection && !selection.isCollapsed &&
          String(selection.toString()).trim().length > 2) return;
      const hit = tokenAtPoint(area, event.clientX, event.clientY);
      if (!hit) return;
      const token = hit.token;
      const hits = [];
      for (const node of findAreas()) {
        const flat = flatten(node);
        let from = 0;
        while (true) {
          const at = flat.text.indexOf(token, from);
          if (at < 0) break;
          // R2V 整篇稿的命中位置已是整篇偏移；六栏即字段偏移，保持一致处理。
          hits.push({area: node, start: at, end: at + token.length,
                     definition: /[：:]/.test(flat.text.slice(at + token.length, at + token.length + 1))});
          from = at + token.length;
        }
      }
      if (!hits.length) return;
      const definition = hits.find(item => item.definition);
      const goal = definition || hits[0];
      const range = locateOffset(flatten(goal.area), goal.start, goal.end);
      if (!range) return;
      goal.area.focus?.({preventScroll: true});   // 先聚焦，再设选区，否则会被折叠
      const sel = root.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      const node = range.startContainer.nodeType === 1
        ? range.startContainer : range.startContainer.parentElement;
      node?.scrollIntoView?.({block: 'nearest', behavior: 'smooth'});
      root.note?.(definition
        ? '已跳到 ' + token + ' 的定义；同编号全文共 ' + hits.length + ' 处'
        : token + ' 没有定义，已定位到第一处引用（共 ' + hits.length + ' 处）');
    });
  }

  /* ---------- 字数角标（每条独立定位，仅标超限） ---------- */
  function updateLengthBadges() {
    for (const area of findAreas()) {
      if (area.__pfBadges) { area.__pfBadges.remove(); area.__pfBadges = null; }
    }
    const counts = latest?.lengths?.counts || {};
    if (!enabled || !latest) return;
    for (const area of findAreas()) {
      const field = fieldOf(area);
      const flat = flatten(area);
      const layout = field === '整篇' ? sectionLayout(flat.text) : null;
      const host = area.getBoundingClientRect();
      const parent = area.parentElement;
      if (!parent) continue;
      const box = doc.createElement('div');
      box.className = 'pf-badges';
      box.style.cssText = 'position:absolute;inset:0;pointer-events:none;z-index:7';
      let count = 0;
      for (const name of Object.keys(counts)) {
        const entries = counts[name] || [];
        if (!entries.length) continue;
        if (field !== '整篇' && name !== field) continue;
        const section = layout ? layout.find(item => item.name === name) : null;
        if (field === '整篇' && !section) continue;
        for (const entry of entries) {
          const local = entry.start ?? 0;
          const offset = section ? section.bodyStart + local : local;
          const range = locateOffset(flat, offset, offset);
          const rect = range?.getClientRects?.()[0];
          const badge = doc.createElement('span');
          const over = entry.count > entry.limit;
          badge.className = 'pf-length-badge' + (over ? ' pf-over' : '');
          badge.textContent = (entry.num ? (entry.kind || '') + entry.num + ' ' : '') +
            entry.count + '/' + entry.limit;
          const top = rect ? rect.top - host.top : 4 + count * 16;
          const left = rect ? Math.min(rect.right - host.left + 4, host.width - 58)
            : host.width - 58;
          badge.style.cssText = 'position:absolute;top:' + Math.max(0, top) + 'px;left:' +
            Math.max(0, left) + 'px';
          box.append(badge);
          count += 1;
        }
      }
      if (!count) continue;
      parent.append(box);
      area.__pfBadges = box;
    }
  }

  /* ---------- 时间辅助：光标插入当前时间、定位暂停 ---------- */
  function player() {
    return doc.getElementById('target-stage')?.querySelector('video,audio') || null;
  }

  function insertCurrentTime() {
    const media = player();
    if (!media || !Number.isFinite(media.currentTime)) {
      root.note?.('目标视频尚未就绪，无法插入当前时间');
      return;
    }
    const area = findAreas().find(node => doc.activeElement === node) ||
      doc.querySelector('.sec-input[data-sec="自然指令"]');
    if (!area) { root.note?.('请先点进正文'); return; }
    root.R2VRichText?.insertText?.(area, '第' + media.currentTime.toFixed(3) + '秒');
  }

  function seekToSeconds(seconds) {
    const media = player();
    if (!media) return;
    try {
      media.pause();
      media.currentTime = Math.max(0, Number(seconds) || 0);
    } catch (_) {}
  }

  /* 切镜点反查：按秒数找到正文中最近的区间，选中并暂停。 */
  function seekFromMark(seconds) {
    seekToSeconds(seconds);
    const value = Number(seconds) || 0;
    const areas = findAreas().filter(area => fieldOf(area) !== '整篇' ? true : false);
    let best = null;
    for (const area of areas) {
      const text = flatten(area).text;
      const re = /(?:^|\n)\s*(\d+(?:\.\d+)?)\s*[-–—~～至]\s*(\d+(?:\.\d+)?)\s*秒/g;
      let match;
      while ((match = re.exec(text))) {
        const start = Number(match[1]), end = Number(match[2]);
        if (value + 0.001 < start) continue;
        if (!best || start >= best.start) {
          best = {area, start, end, offset: match.index + match[0].indexOf(match[1])};
        }
      }
    }
    if (!best) return;
    const range = locateOffset(flatten(best.area), best.offset,
      best.offset + String(best.start).length);
    if (!range) return;
    const selection = root.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    best.area.focus?.({preventScroll: true});
    root.note?.('已定位到 ' + best.start + '-' + best.end + ' 秒区间并暂停');
  }

  /* 按当前播放时间反查正文区间：切镜点/时间点 → 自然指令里对应那段。 */
  function seekCurrentInText() {
    const media = player();
    if (!media || !Number.isFinite(media.currentTime)) {
      root.note?.('目标视频尚未就绪，无法反查');
      return;
    }
    seekFromMark(media.currentTime);
  }

  /* ---------- 收集当前工作稿（只读对照不参与） ---------- */
  function collectFields() {
    const fields = {};
    for (const area of findAreas()) {
      if (isReadOnly(area)) continue;
      const field = fieldOf(area);
      if (field === '整篇' || field === '整篇质检稿') {
        const whole = flatten(area).text;
        const layout = sectionLayout(whole);
        if (layout.length) {
          for (const section of layout) {
            fields[section.name] = whole.slice(section.bodyStart, section.bodyEnd).trim();
          }
        } else if (whole.trim()) {
          fields['整篇'] = whole;
        }
      } else {
        fields[field] = flatten(area).text;
      }
    }
    return fields;
  }

  function scopeOf(fields, project) {
    const expected = project === 'r2v' ? R2V_FIELDS : T2V_FIELDS;
    return expected.every(name => Object.prototype.hasOwnProperty.call(fields, name))
      ? 'full' : 'partial';
  }

  /* ---------- 刷新统一诊断 ---------- */
  function refresh(options) {
    const owner = currentTask();
    if (!owner || !owner.id) { updateBadge(); return Promise.resolve(null); }
    const fields = collectFields();
    if (!Object.keys(fields).length) { updateBadge(); return Promise.resolve(null); }
    const project = owner.project === 'r2v' ? 'r2v' : 't2v';
    const role = currentRole(owner);
    const key = owner.id + ':' + role + ':' + JSON.stringify(fields);
    if (key === signature && !options?.force) return Promise.resolve(latest);
    signature = key;
    requestSeq += 1;
    const seq = requestSeq;
    const payload = {
      task_id: owner.id, project, role,
      template: owner.template || '',
      scope: scopeOf(fields, project),
      docs: [role === 'quality' ? 'quality' : (role === 'machine' ? 'machine' : 'annotated')],
      fields,
      assets: owner.assets || [], duration: owner.duration,
      limits: root.R2VProofreadLimits || undefined,
      rules: ruleSettings.custom || [],
      disabled_builtin: ruleSettings.disabled_builtin || [],
      options: {pairs: root.R2VProofreadPairs !== false},
    };
    return root.api('proofread_check', payload).then(result => {
      if (seq !== requestSeq) return latest;   // 过期返回直接丢弃
      const parsed = JSON.parse(result.message || '{}');
      if (parsed.task_id !== String(owner.id)) return latest;
      latest = parsed;
      latest.lengths = latest.lengths || {counts: {}};
      render();
      return latest;
    }).catch(error => {
      if (seq !== requestSeq) return latest;
      updateBadge();
      root.note?.('校对检查未完成：' + (error?.message || '未知错误') + '；可继续编辑，稍后自动重试');
      return latest;
    });
  }

  /* ---------- 复制前复查 ---------- */
  async function preflight(field) {
    const owner = currentTask();
    if (!owner?.id) {
      return {status: 'check_failed', count: 0, note: '未取到当前题，静态检查未完成'};
    }
    try {
      await refresh({force: true});
      const check = await root.api('proofread_preflight', {
        task_id: owner.id, project: owner.project === 'r2v' ? 'r2v' : 't2v',
        field: field || undefined,
        fields: collectFields(), assets: owner.assets || [],
        duration: owner.duration, rules: ruleSettings.custom || [],
        role: currentRole(owner),
      });
      return JSON.parse(check.message || '{}');
    } catch (error) {
      return {status: 'check_failed', count: 0, serious: [], review: [], format: [],
              note: '检查异常，可继续复制；静态检查未完成（' + (error?.message || '') + '）'};
    }
  }

  /* 复制前浮层：确定错误、待核对分级，支持定位、返回修改、仍然复制。 */
  function guardCopy(action, field) {
    return preflight(field).then(report => {
      if (report.status === 'check_failed') {
        return new Promise(resolve => {
          const html = '<h3 style="margin:0 0 8px;font-size:15px">复制前检查未完成</h3>' +
            '<p class="pf-preflight-note">' + escapeHtml(report.note || '检查异常') +
            '。你仍可继续复制，但本次没有静态检查结果。</p>' +
            '<div class="pf-list-foot"><button type="button" id="pf-back">返回修改</button>' +
            '<button type="button" id="pf-still-copy">仍然复制</button></div>';
          root.showDialog?.(html, () => {
            doc.getElementById('pf-back').onclick = () => {
              root.hideDialog?.(); resolve(false);
            };
            doc.getElementById('pf-still-copy').onclick = () => {
              root.hideDialog?.(); resolve(action());
            };
          });
        });
      }
      if (!report.count) return action();
      return new Promise(resolve => {
        const items = [...(report.serious || []), ...(report.review || []),
                       ...(report.format || [])];
        const html = '<h3 style="margin:0 0 8px;font-size:15px">复制前检查</h3>' +
          '<p class="pf-preflight-note">静态预检发现 ' + items.length +
          ' 项（' + (field ? '当前格 + 跨字段' : '整篇全部字段') +
          '）。系统选区复制、原文件复制和质检意见复制不受影响。</p>' +
          '<div class="pf-list">' + items.map((item, index) =>
            '<button type="button" class="pf-list-item ' + (LEVEL_STYLE[item.level]?.cls || '') +
            '" data-index="' + index + '">' + (LEVEL_STYLE[item.level]?.label || item.level) +
            '· ' + escapeHtml(item.field || '整篇') + '：' + escapeHtml(item.reason) + '</button>'
          ).join('') + '</div>' +
          '<div class="pf-list-foot"><button type="button" id="pf-back">返回修改</button>' +
          '<button type="button" id="pf-still-copy">仍然复制</button></div>';
        root.showDialog?.(html, () => {
          doc.querySelectorAll('.pf-list-item').forEach(button => {
            button.onclick = () => focusFinding(items[Number(button.dataset.index)]);
          });
          doc.getElementById('pf-back').onclick = () => {
            root.hideDialog?.(); resolve(false);
          };
          doc.getElementById('pf-still-copy').onclick = () => {
            root.hideDialog?.(); resolve(action());
          };
        });
      });
    });
  }

  /* ---------- 绑定 ---------- */
  function bind() {
    mountBar();
    for (const area of findAreas()) {
      attachHover(area);
      attachNumberJump(area);
      if (area.__pfBound) continue;
      area.__pfBound = true;
      area.addEventListener('compositionstart', () => { composing = true; });
      area.addEventListener('compositionend', () => { composing = false; schedule(); });
      area.addEventListener('input', () => {
        undoArmed = false;      // 用户继续输入后，浏览器撤销栈重新接管
        undoStack = [];
        schedule();
      });
      area.addEventListener('scroll', () => { if (enabled) render(); }, {passive: true});
    }
    // T2V 每栏「复制」按钮接入复制前检查；原文件复制与系统选区复制不拦截。
    for (const button of doc.querySelectorAll('#sections-doc .sec-copy')) {
      if (button.__pfGuarded) continue;
      button.__pfGuarded = true;
      const original = button.onclick;
      const field = button.closest('.sec-card')?.dataset.sec || '';
      button.onclick = async event => {
        const proceed = await guardCopy(() => original?.(event), field);
        if (proceed === false) root.note?.('已返回修改，未复制');
      };
    }
    root.addEventListener?.('resize', () => { if (enabled) render(); });
    doc.addEventListener('keydown', event => {
      if (!(event.key === 'z' || event.key === 'Z')) return;
      if (!(event.metaKey || event.ctrlKey) || event.shiftKey || event.altKey) return;
      if (undoBatch()) { event.preventDefault(); event.stopPropagation(); }
    }, true);
  }

  const host = doc.getElementById('sections-doc') || doc.body;
  new MutationObserver(() => { bind(); schedule(); }).observe(host, {childList: true, subtree: false});
  // 切题/切项目/切稿件角色：r2v_quality 与 review.html 都会改 DOM，统一走绑定后重算
  new MutationObserver(() => { bind(); schedule(); }).observe(doc.body,
    {attributes: true, attributeFilter: ['hidden', 'class']});
  bind();
  applyEnabled();
  refresh();

  root.R2VProofread = {
    refresh, render, schedule, bind, preflight, guardCopy, focusFinding,
    renumber, openRenumber, formatPreview, applyEdits, undoBatch,
    insertCurrentTime, seekToSeconds, seekFromMark, seekCurrentInText,
    resolveOffset, sectionLayout, collectFields,
    loadRules(data) { ruleSettings = data || {builtin: [], custom: [], disabled_builtin: []}; refresh({force: true}); },
    get findings() { return latest?.findings || []; },
    get diagnosis() { return latest; },
    get enabled() { return enabled; },
    get currentTask() { return currentTask(); },
    setEnabled,
    LEVEL_STYLE,
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
