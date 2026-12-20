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
  let hoverBox = null, hoverKey = null, hoverTimer = 0, hoverClose = 0, hoverPinned = false;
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
    const clip = area.getBoundingClientRect();
    const visibleTop = clip.top;
    const visibleBottom = clip.bottom;
    const fragment = doc.createDocumentFragment();
    for (const item of items) {
      const positions = item.locations || [{start: item.start, end: item.end}];
      for (const position of positions) {
        const range = locateOffset(flat, position.start, position.end);
        if (!range) continue;
        for (const rect of range.getClientRects()) {
          if (!rect.width || !rect.height) continue;
          if (rect.bottom < visibleTop || rect.top > visibleBottom) continue;
          const left = Math.max(rect.left, clip.left), right = Math.min(rect.right, clip.right);
          const top = Math.max(rect.top, clip.top), bottom = Math.min(rect.bottom, clip.bottom);
          if (right <= left || bottom <= top) continue;
          const style = LEVEL_STYLE[item.level] || LEVEL_STYLE.review;
          const mark = doc.createElement('span');
          mark.className = 'pf-mark ' + style.cls;
          mark.style.cssText = 'position:absolute;left:' + (left - host.left) + 'px;' +
            'top:' + (top - host.top) + 'px;width:' + (right - left) + 'px;' +
            'height:' + (bottom - top) + 'px';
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
    const findings = (latest.findings || []).filter(item => item.level !== 'info');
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
    const findings = (latest.findings || []).filter(item => item.level !== 'info');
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
    return {taskId: String(currentTask()?.id), area, text: flat.text, runs: flat.runs.map(run => ({text: run.text, color: run.color}))};
  }

  function restore(snapshotItem) {
    if (!snapshotItem || snapshotItem.taskId !== String(currentTask()?.id)) return;
    const {area, text, runs} = snapshotItem;
    if (!area?.isConnected) return;
    if (root.R2VRichText?.write) root.R2VRichText.write(area, text, runs);
    else area.textContent = text;
    area.dispatchEvent(new Event('input', {bubbles: true}));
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
  function pointTextInfo(area, x, y) {
    let node = null, offset = 0;
    if (typeof doc.caretRangeFromPoint === 'function') {
      const r = doc.caretRangeFromPoint(x, y);
      if (r) { node = r.startContainer; offset = r.startOffset; }
    } else if (typeof doc.caretPositionFromPoint === 'function') {
      const p = doc.caretPositionFromPoint(x, y);
      if (p) { node = p.offsetNode; offset = p.offset; }
    }
    if (!node || !area.contains(node)) return null;
    if (node.nodeType === 3) {
      const txt = node.nodeValue || '';
      const lo = Math.max(0, offset - 16), hi = Math.min(txt.length, offset + 16);
      return {node, offset, snippet: txt.slice(lo, hi)};
    }
    return {node, offset, snippet: null};
  }
  function tokenAtPoint(area, x, y) {
    const info = pointTextInfo(area, x, y);
    if (info && info.snippet !== null && !/[<>]|主体|场景|图片|视频|音频/.test(info.snippet)) {
      return null;
    }
    const flat = flatten(area);
    for (const match of flat.text.matchAll(/<(主体|场景|图片|视频|音频)([1-9]\d*)>/g)) {
      const begin = [...flat.text.slice(0, match.index)].length;
      const range = locateOffset(flat, begin, begin + [...match[0]].length);
      if (!range || ![...range.getClientRects()].some(rect =>
          x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom)) continue;
      return {term: match[1], index: match[2], token: match[0], range,
              role: ASSET_ROLE[match[1]] || null, kind: ASSET_ROLE[match[1]] ? 'asset' : 'entity'};
    }
    return null;
  }

  function assetIndexOf(asset) {
    if (asset && Number.isInteger(Number(asset.index)) && Number(asset.index) > 0) return Number(asset.index);
    const id = String(asset?.id || '');
    if (id.includes('#')) {
      const tail = Number(id.split('#').pop());
      if (Number.isInteger(tail) && tail > 0) return tail;
    }
    const m = String(asset?.label || '').match(/(\d+)/);
    return m ? Number(m[1]) : 0;
  }

  function assetList(owner) {
    const counts = {};
    return (owner?.assets || []).map(asset => {
      const role = String(asset.role || '').replace(/^reference_/, '');
      counts[role] = (counts[role] || 0) + 1;
      const roleIndex = Number(asset.role_index) || counts[role];
      return {
        id: asset.id, role, index: assetIndexOf(asset), roleIndex, label: asset.label, url: asset.url,
        ready: asset.ready, status: asset.status,
      };
    });
  }

  function findMatchingAsset(owner, hit) {
    const items = assetList(owner).filter(item => item.role === hit.role);
    return items.find(item => String(item.index) === String(hit.index)) ||
      (items.length && items.every(i => i.index > items.length)
        ? items.find(item => String(item.roleIndex) === String(hit.index)) : null);
  }

  function attachHover(area) {
    if (area.__pfHoverBound) return;
    area.__pfHoverBound = true;
    let hoverRaf = 0, lastMove = null;
    area.addEventListener('pointermove', event => {
      if (hoverPinned) return;
      if (event.buttons || composing || !root.getSelection?.()?.isCollapsed) { hideHover(); return; }
      lastMove = {x:event.clientX, y:event.clientY};
      if (hoverRaf) return;
      hoverRaf = (root.requestAnimationFrame || (fn => fn()))(() => {
        hoverRaf = 0;
        if (!lastMove || !area.isConnected) return;
        const {x,y} = lastMove;
        const hit = tokenAtPoint(area,x,y);
        if (!hit || hit.kind !== 'asset') { scheduleHoverClose(); return; }
        const owner = currentTask();
        const key = owner?.id + hit.token;
        clearTimeout(hoverClose);
        if (hoverKey === key) return;
        clearTimeout(hoverTimer);
        hoverKey = key;
        hoverTimer = setTimeout(() => {
          if (owner?.id !== currentTask()?.id || !area.getClientRects().length) { hideHover(); return; }
          const asset = findMatchingAsset(owner, hit);
          showHover(asset, hit.token, x, y, key);
        },300);
      });
    }, {passive:true});
    area.addEventListener('pointerleave', () => {lastMove=null;scheduleHoverClose();});
    area.addEventListener('dblclick', event => {
      if (composing || event.ctrlKey || event.metaKey) return;
      const hit=tokenAtPoint(area,event.clientX,event.clientY);
      if(!hit)return;
      const selection=root.getSelection();
      selection.removeAllRanges();
      selection.addRange(hit.range);
      hideHover();
    });
  }

  function scheduleHoverClose() {
    if (hoverPinned || hoverBox?.querySelector('video')?.paused===false) return;
    clearTimeout(hoverTimer);
    clearTimeout(hoverClose);
    if (!hoverBox) { hoverKey=null; return; }
    hoverKey = hoverBox.dataset.assetToken;
    hoverClose = setTimeout(hideHover,550);
  }

  function appendMediaPreview(container, asset) {
    if (!asset?.ready || !asset.url) return;
    const element=doc.createElement(asset.role==='image'?'img':asset.role);
    element.src=asset.url;
    if (asset.role==='image') {
      element.alt=asset.label||'参考图片';
    } else {
      element.controls=true;
      element.preload='metadata';
      element.addEventListener('play',()=>{
        const peer=typeof root.target==='function'?root.target():doc.querySelector('#target-stage video');
        if(peer && !peer.paused)peer.pause();
      });
    }
    if(asset.role==='video'||asset.role==='image'){
      const expand=event=>{
        event.preventDefault();event.stopPropagation();
        root.R2VImmersivePreview?.open(element,asset.label,{kind:'reference'});
      };
      if(asset.role==='image'){
        element.title='点击放大';element.onclick=expand;
      }else{
        element.playsInline=true;
        element.title='点击播放或暂停，双击放大';
        element.ondblclick=expand;
        const controls=doc.createElement('div');
        const play=doc.createElement('button'),large=doc.createElement('button');
        play.textContent='播放';large.textContent='放大';
        const toggle=()=>{
          if(!element.paused){element.pause();return;}
          element.play().catch(()=>{play.textContent='播放失败，重试';});
        };
        play.onclick=toggle;large.onclick=expand;
        element.addEventListener('play',()=>play.textContent='暂停');
        element.addEventListener('pause',()=>play.textContent='播放');
        element.addEventListener('click',e=>{
          if(element.closest('#r2v-media-viewer')||e.offsetY>element.clientHeight-38)return;
          e.preventDefault();toggle();
        });
        controls.append(play,large);container.append(element,controls);return;
      }
    }
    container.append(element);
  }

  function showHover(asset, token, x, y, key) {
    hoverBox?.remove();
    hoverBox=doc.createElement('div');
    hoverBox.className='pf-hover';
    hoverBox.dataset.assetToken=key;
    const label=doc.createElement('div');
    label.textContent=asset ? (asset.label||token)+' · '+(asset.ready?'已就绪':(asset.status||'未就绪')) :
      token+' 不在当前题素材清单';
    hoverBox.append(label);
    appendMediaPreview(hoverBox,asset);
    if (asset?.ready) {
      const pin=doc.createElement('button');
      pin.type='button';
      pin.textContent='📌';pin.title='保持预览';pin.setAttribute('aria-label','保持预览');pin.setAttribute('aria-pressed','false');
      pin.onmousedown=event=>event.preventDefault();
      pin.onclick=()=>{
        hoverPinned=!hoverPinned;
        pin.title=hoverPinned?'取消保持预览':'保持预览';pin.setAttribute('aria-pressed',String(hoverPinned));
        if(!hoverPinned)hideHover();
      };
      const close=doc.createElement('button');close.textContent='×';close.title='关闭预览';close.onclick=hideHover;
      label.append(pin,close);
    }
    hoverBox.addEventListener('pointerenter',()=>clearTimeout(hoverClose));
    hoverBox.addEventListener('pointerleave',scheduleHoverClose);
    doc.body.append(hoverBox);
    const {width,height}=hoverBox.getBoundingClientRect();
    hoverBox.style.left=Math.max(8,Math.min(x+8,root.innerWidth-width-8))+'px';
    hoverBox.style.top=Math.max(8,y+height+12<root.innerHeight?y+8:y-height-8)+'px';
  }

  function addDefinitionMedia(container, description) {
    const owner=currentTask();
    if(!owner || !description)return;
    const seen=new Set();
    const matches=[];
    for(const ref of description.matchAll(/<(图片|视频|音频)([1-9]\d*)>/g)){
      const asset=findMatchingAsset(owner,{role:ASSET_ROLE[ref[1]],index:ref[2]});
      if(!asset?.ready||seen.has(asset.id))continue;
      seen.add(asset.id);matches.push(asset);
    }
    if(!matches.length)return;
    const preview=doc.createElement('div');
    const choices=doc.createElement('select');
    choices.setAttribute('aria-label','关联参考素材');
    for(const [index,asset] of matches.entries()){
      const option=doc.createElement('option');
      option.value=String(index);
      option.textContent=asset.label;
      choices.append(option);
    }
    const change=()=>{preview.replaceChildren();appendMediaPreview(preview,matches[Number(choices.value)]);};
    choices.onchange=change;
    container.prepend(preview);
    if(matches.length>1)container.prepend(choices);
    change();
  }

  doc?.addEventListener('pearcy-page-change', hideHover);
  doc?.addEventListener('keydown',event=>{if(event.key==='Escape')hideHover();});
  function hideHover() {
    clearTimeout(hoverTimer);
    clearTimeout(hoverClose);
    hoverPinned=false;
    hoverKey=null;
    if (hoverBox) { hoverBox.querySelector('video,audio')?.pause();hoverBox.remove(); hoverBox = null; }
  }

  /* ---------- 编号单击联动：跳定义 / 临时标出全部同编号 ---------- */
  function attachNumberJump(area) {
    if (area.__pfJumpBound) return;
    area.__pfJumpBound = true;
    area.addEventListener('click', event => {
      if (!event.metaKey && !event.ctrlKey) return;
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
      if (hit.kind === 'asset') {
        const asset = findMatchingAsset(currentTask(), hit);
        if (asset?.id) {
          const cards = [...doc.querySelectorAll('#review-assets .refcard')];
          const card = cards.find(c => c.dataset.importAsset === asset.id);
          if (card) {
            card.scrollIntoView?.({block: 'nearest', inline: 'nearest', behavior: 'smooth'});
            if (asset.ready) card.click();
          }
        }
      }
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

  function roundSecondHalfDown(value) {
    const n = Number(value);
    if (!Number.isFinite(n) || n <= 0) return 0;
    const base = Math.floor(n);
    return (n - base) > 0.5 + 1e-9 ? base + 1 : base;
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
    root.R2VRichText?.insertText?.(area, '第' + roundSecondHalfDown(media.currentTime) + '秒');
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
    const areas = findAreas();
    let best = null;
    for (const area of areas) {
      const text = flatten(area).text;
      const re = /(?:^|\n)\s*(\d+(?:\.\d+)?)\s*[-–—~～至]\s*(\d+(?:\.\d+)?)\s*秒/g;
      let match;
      while ((match = re.exec(text))) {
        const start = Number(match[1]), end = Number(match[2]);
        if (value + 0.001 < start || value > end + 0.001) continue;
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
    const key = owner.id + ':' + role + ':' + JSON.stringify([fields, owner.assets, owner.duration, owner.template, ruleSettings]);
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
      if(localStorage.getItem('pearcy.info')!=='on') parsed.findings=(parsed.findings||[]).filter(item=>item.level!=='info');
      latest = parsed;
      doc.dispatchEvent(new Event('pearcy-proofread-change'));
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
        template: owner.template || '',
        disabled_builtin: ruleSettings.disabled_builtin || [],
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
  // 切题/切项目/切稿件角色：仅在影响文稿模式或显隐的类变动时重算，忽略媒体预览/控制栏类切换。
  let lastProofBodyKey = '';
  new MutationObserver(() => {
    const body = doc.body;
    const key = [
      body.classList.contains('review-mode'),
      body.classList.contains('r2v-quality-active'),
      body.classList.contains('t2v-task'),
      body.classList.contains('apple-document'),
      body.hidden,
    ].join(':');
    if (key === lastProofBodyKey) return;
    lastProofBodyKey = key;
    bind();
    schedule();
  }).observe(doc.body, {attributes: true, attributeFilter: ['hidden', 'class']});
  bind();
  applyEnabled();
  refresh();

  root.R2VProofread = {
    refresh, render, schedule, bind, preflight, guardCopy, focusFinding,
    renumber, openRenumber, formatPreview, applyEdits, undoBatch,
    addDefinitionMedia, insertCurrentTime, roundSecondHalfDown, seekToSeconds, seekFromMark, seekCurrentInText,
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


/* Independent visual annotations. Manuscript DOM and clipboard runs stay untouched. */
(() => {
  'use strict';
  const selector = '#quality-page, #sections-doc .sec-input[data-sec]';
  const palette = [
    ['#eeeaf6', '#d4c7e8'], ['#e8eff7', '#bccfe3'], ['#e9f1eb', '#bdd4c1'],
    ['#f7ece3', '#e3c7af'], ['#f5e9ef', '#dfbdd0'], ['#e7f0ef', '#b4d3d0'],
  ];
  const layer = document.createElement('div');
  layer.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:7;overflow:hidden';
  layer.setAttribute('aria-hidden', 'true');
  document.body.append(layer);
  const tip = document.createElement('div');
  tip.dataset.subjectTip = 'true';
  tip.style.cssText = 'position:fixed;z-index:10010;pointer-events:auto;background:linear-gradient(#fff,#f5f7fa);color:#263447;padding:10px 14px;border:1px solid #cbd5e2;box-shadow:inset 0 1px #fff,0 6px 22px #26344728;border-radius:9px;font-size:13px;max-width:min(340px,35vw);line-height:1.7;white-space:pre-line';
  tip.hidden = true;
  document.body.append(tip);
  let enabled = localStorage.getItem('pearcy.subject-colors') !== 'off';
  let focusId = null, locked = null, timer = null, frame = null, composing = false, hoverDelay = null, hideDelay = null, tipAnchor = null;
  let lastKey = '', entries = [], wordEntries = [], definitions = new Map();
  let sceneEntries = [], sceneDefinitions = new Map(), pendingScene = null;
  const tokenPattern = () => /<主体([1-9]\d*)>/g;
  function areas() {
    return [...document.querySelectorAll(selector)].filter(area => area.getClientRects().length);
  }
  function rangeAt(flat, start, end) {
    const segments = flat.segments || [];
    function endpoint(offset, isEnd) {
      const valid = segments.filter(s => s.node && !s.virtual);
      const match = valid.find(s => isEnd ? offset > s.start && offset <= s.end : offset >= s.start && offset < s.end);
      return match ? {node: match.node, offset: match.nodeStart + offset - match.start} : null;
    }
    const a = endpoint(start, false), b = endpoint(end, true);
    if (!a || !b) return null;
    const range = document.createRange();
    try { range.setStart(a.node, a.offset); range.setEnd(b.node, b.offset); return range; }
    catch (_) { return null; }
  }
  function refresh() {
    timer = null;
    if (composing) return;
    const owner = window.r2vTask?.() || window.task?.();
    const key = String(owner?.uid || owner?.id || 'current');
    if (key !== lastKey) { lastKey = key; locked = focusId = null; tip.hidden = true; }
    entries = []; wordEntries = []; definitions = new Map();
    sceneEntries = []; sceneDefinitions = new Map();
    if (pendingScene || tipAnchor?.scene) {
      clearTimeout(hoverDelay);
      pendingScene = tipAnchor = null;
      tip.hidden = true;
    }
    for (const area of areas()) {
      const flat = window.R2VRichText?.flatten(area);
      if (!flat) continue;
      // Quoted speech and screen literals cannot introduce manuscript entities.
      // Only complete, balanced pairs exempt their contents.
      const allowed = [];
      const pairs = {'【':'】', '《':'》', '{':'}'};
      const pending = [];
      for (const m of flat.text.matchAll(/[【】《》{}]/g)) {
        const token = m[0];
        if (pairs[token]) {
          pending.push([m.index, pairs[token]]);
        } else if (pending.at(-1)?.[1] === token) {
          allowed.push([pending.pop()[0], m.index + 1]);
        } else {
          pending.length = 0;
        }
      }
      const protectedSpans = allowed.filter(([start]) => flat.text[start] !== '《');
      for (const match of flat.text.matchAll(/<场景([1-9]\d*)>/g)) {
        const start = match.index, end = start + match[0].length, id = match[1];
        if (allowed.some(([a, b]) => start >= a && start < b)) continue;
        const definition = flat.text.slice(end).match(/^[ \t]*[：:]([^\n]*)/);
        if (definition?.[1].trim() && !sceneDefinitions.has(id)) {
          sceneDefinitions.set(id, definition[1].trim());
        }
        sceneEntries.push({area, flat, id, start, end});
      }
      const addIssue = (start,end,message,kind) => wordEntries.push({area,flat,word:flat.text.slice(start,end),start,end,message,kind});
      for (const match of flat.text.matchAll(/缓缓|微微|慢慢/g)) {
        if (allowed.some(([a,b]) => match.index >= a && match.index < b)) continue;
        addIssue(match.index, match.index + match[0].length, '项目禁用词：' + match[0]);
      }
      const headingSpaces = new Set([...flat.text.matchAll(/^## /gm)].map(m => m.index + 2));
      for (const m of flat.text.matchAll(/[\p{Zs}\t\v\f\u0085\u200B\u2060\uFEFF]/gu)) {
        if (headingSpaces.has(m.index) || allowed.some(([a,b]) => m.index >= a && m.index < b)) continue;
        addIssue(m.index, m.index + m[0].length, '多余空格或不可见字符', 'space');
      }
      const stack=[];
      for(let i=0;i<flat.text.length;i++){
        const c=flat.text[i];
        if(c==='《') stack.push(i);
        if(c==='》'){if(stack.length)stack.pop();else addIssue(i,i+1,'缺少左书名号《');}
      }
      for(const i of stack)addIssue(i,i+1,'缺少右书名号》');
      const defs=new Map();
      for(const m of flat.text.matchAll(/<(主体|场景|图片|视频|音频)([1-9]\d*)>[：:]/g)){
        const key=m[1]+m[2];
        if(defs.has(key))addIssue(m.index,m.index+m[0].length,'重复定义 '+key+'，请核对第一次定义');
        else defs.set(key,m.index);
      }
      const hits = [...flat.text.matchAll(tokenPattern())].filter(m => !protectedSpans.some(([a,b]) => m.index >= a && m.index < b));
      for (const m of hits) {
        const id = m[1];
        if (/^[：:]/.test(flat.text.slice(m.index + m[0].length))) {
          const description=flat.text.slice(m.index + m[0].length + 1).split('\n')[0].trim();
          if(!definitions.has(id))definitions.set(id,description);
          else if(definitions.get(id)!==description)definitions.set(id,'');
        }
        entries.push({area, flat, id, start: m.index, end: m.index + m[0].length});
      }
    }
    mountButton();
    updateTracking();
    paint();
  }
  function reviewVisible() {
    return !document.getElementById('review')?.hidden;
  }
  document.addEventListener('pearcy-page-change', () => {
    clearTimeout(hoverDelay); clearTimeout(hideDelay); tipAnchor = null;
    pendingScene = null;
    tip.hidden = true;
    layer.replaceChildren();
    clearNativeHighlights();
    clearTimeout(timer);
    if (reviewVisible()) schedule();
  });
  const useNativeHighlights = typeof CSS !== 'undefined' && !!CSS.highlights && typeof Highlight === 'function';
  const nativeHighlightKeys = [
    ...Array.from({length: palette.length}, (_, i) => 'pearcy-subj-' + i),
    ...Array.from({length: palette.length}, (_, i) => 'pearcy-subj-act-' + i),
    'pearcy-word-issue',
  ];
  function clearNativeHighlights() {
    if (!useNativeHighlights) return;
    for (const k of nativeHighlightKeys) CSS.highlights.delete(k);
  }
  function paint() {
    frame = null;
    layer.replaceChildren();
    clearNativeHighlights();
    if (!reviewVisible() || composing) return;
    if (useNativeHighlights) {
      const buckets = new Map();
      const push = (key, range) => {
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push(range);
      };
      for (const entry of [...(enabled ? entries : []), ...wordEntries]) {
        if (entry.kind === 'space') continue;
        if (!entry.area.isConnected || !entry.area.getClientRects().length) continue;
        const range = rangeAt(entry.flat, entry.start, entry.end);
        if (!range) continue;
        if (entry.word) {
          push('pearcy-word-issue', range);
        } else {
          const active = entry.id === (locked || focusId);
          const idx = ((Number(entry.id) || 1) - 1) % palette.length;
          push((active ? 'pearcy-subj-act-' : 'pearcy-subj-') + idx, range);
        }
      }
      for (const [key, ranges] of buckets) {
        try { CSS.highlights.set(key, new Highlight(...ranges)); } catch (_) {}
      }
    }
    const fragment = document.createDocumentFragment();
    for (const entry of [...(enabled ? entries : []), ...wordEntries]) {
      if (useNativeHighlights && entry.kind !== 'space') continue;
      if (!entry.area.isConnected || !entry.area.getClientRects().length) continue;
      const active = entry.id === (locked || focusId);
      // Keep other subjects visible while one identity is locked.
      
      const range = rangeAt(entry.flat, entry.start, entry.end);
      if (!range) continue;
      const clip = entry.area.getBoundingClientRect();
      for (const rect of range.getClientRects()) {
        const left = Math.max(rect.left,clip.left,0), right = Math.min(rect.right,clip.right,innerWidth);
        const top = Math.max(rect.top,clip.top,0), bottom = Math.min(rect.bottom,clip.bottom,innerHeight);
        if (entry.kind === 'space') {
          if (rect.right < clip.left || rect.left >= clip.right || bottom <= top) continue;
          const mark = document.createElement('span');
          mark.className = 'pearcy-space-dot';
          mark.style.left = (left + Math.max(0, right - left) / 2) + 'px';
          mark.style.top = (bottom - 2) + 'px';
          fragment.append(mark);
          continue;
        }
        if (right <= left || bottom <= top) continue;
        const mark = document.createElement('span');
        const p = palette[((Number(entry.id) || 1) - 1) % palette.length];
        mark.style.cssText = 'position:absolute;pointer-events:none;border-radius:3px;mix-blend-mode:multiply;' +
          'left:'+left+'px;top:'+top+'px;width:'+(right-left)+'px;height:'+(bottom-top)+'px;' +
          'background:'+p[active ? 1 : 0]+';opacity:'+(active ? '.58' : '.36');
        if (Number(entry.id) > palette.length) mark.style.borderBottom = '1px solid '+p[1];
        if (entry.word) {
          mark.style.background = 'transparent';
          mark.style.opacity = '1';
          mark.style.borderBottom = '1px solid #c33e30';
          mark.style.transform = 'translateY(3px)';
          mark.style.borderRadius = '0';
        }
        fragment.append(mark);
      }
    }
    layer.append(fragment);
  }
  function schedule() {
    if (composing) return;
    clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      refresh();
    }, 160);
  }
  function repaint() { if (!frame) frame = requestAnimationFrame(paint); }
  function clearFocus() {
    clearTimeout(hoverDelay);
    pendingScene = null;
    clearTimeout(hideDelay);
    hideDelay = setTimeout(() => {
      focusId = locked; tip.hidden = true; repaint();
    }, 200);
  }
  let hoverMoveRaf = 0, pendingHoverEvent = null;
  function hover(event) {
    if (!reviewVisible()) return;
    if (event.buttons || composing || !getSelection()?.isCollapsed) { clearFocus(); return; }
    pendingHoverEvent = {target: event.target, clientX: event.clientX, clientY: event.clientY};
    if (hoverMoveRaf) return;
    hoverMoveRaf = requestAnimationFrame(() => {
      hoverMoveRaf = 0;
      const ev = pendingHoverEvent;
      pendingHoverEvent = null;
      if (!ev || !reviewVisible()) return;
      runHover(ev);
    });
  }
  function runHover(event) {
    clearTimeout(hideDelay);
    if(tip.contains(event.target))return;
    const area = event.target?.closest?.(selector);
    if (!area) { clearFocus(); return; }
    if (composing || !getSelection()?.isCollapsed) { clearFocus(); return; }
    // O(1) 快速剪枝：若鼠标下方文本邻域没有任何主体/场景/禁用词/书名号/空格特征，直接跳过全篇 Range 测绘。
    if (typeof document.caretRangeFromPoint === 'function') {
      const cr = document.caretRangeFromPoint(event.clientX, event.clientY);
      if (cr && cr.startContainer?.nodeType === 3 && area.contains(cr.startContainer)) {
        const txt = cr.startContainer.nodeValue || '';
        const lo = Math.max(0, cr.startOffset - 16), hi = Math.min(txt.length, cr.startOffset + 16);
        const near = txt.slice(lo, hi);
        if (!/[<>《》\s\u00a0\u3000]|主体|场景|缓缓|微微|慢慢/.test(near)) {
          clearFocus();
          return;
        }
      }
    }
    const scene = sceneEntries.find(entry => entry.area === area &&
      [...(rangeAt(entry.flat, entry.start, entry.end)?.getClientRects() || [])].some(r =>
        event.clientX >= r.left && event.clientX <= r.right && event.clientY >= r.top && event.clientY <= r.bottom));
    if (scene) {
      if (pendingScene === scene || (tipAnchor?.scene === scene && !tip.hidden)) return;
      clearTimeout(hoverDelay);
      tip.hidden = true;
      pendingScene = scene;
      const {clientX, clientY} = event;
      hoverDelay = setTimeout(() => {
        pendingScene = null;
        if (!scene.area.isConnected || !scene.area.getClientRects().length || !reviewVisible()) return;
        tipAnchor = {scene};
        const description = sceneDefinitions.get(scene.id);
        tip.textContent = '场景' + scene.id + '\n' + (description ? description.slice(0, 300) : '当前稿件未找到定义');
        window.R2VProofread?.addDefinitionMedia(tip, description);
        tip.style.maxHeight = '40vh';
        tip.style.overflow = 'auto';
        tip.style.overflowWrap = 'anywhere';
        tip.hidden = false;
        const {width, height} = tip.getBoundingClientRect();
        tip.style.left = Math.max(8, Math.min(clientX + 14, innerWidth - width - 8)) + 'px';
        tip.style.top = Math.max(8, clientY + height + 22 <= innerHeight ?
          clientY + 14 : clientY - height - 12) + 'px';
      }, 300);
      return;
    }
    if (pendingScene || tipAnchor?.scene) {
      clearTimeout(hoverDelay);
      pendingScene = tipAnchor = null;
      tip.hidden = true;
    }
    const wordHit = wordEntries.find(entry => entry.area === area && [...(rangeAt(entry.flat,entry.start,entry.end)?.getClientRects() || [])]
      .some(r => event.clientX >= r.left && event.clientX <= r.right && event.clientY >= r.top && event.clientY <= r.bottom));
    if (wordHit) {
      clearTimeout(hoverDelay);
      tip.textContent = wordHit.message || (/^(缓缓|微微|慢慢)$/.test(wordHit.word)
        ? '项目禁用词：'+wordHit.word+'。按实际动作改写或删除。'
        : '重复用词：'+wordHit.word+'。核对并删除多余部分。');
      tip.style.left = Math.max(12,Math.min(area.getBoundingClientRect().left+12,innerWidth-360))+'px';
      tip.style.top = Math.max(12,Math.min(area.getBoundingClientRect().top+12,innerHeight-150))+'px';
      tip.hidden = false;
      return;
    }
    if (!enabled) { clearFocus(); return; }
    const hit = entries.find(entry => entry.area === area && [...(rangeAt(entry.flat,entry.start,entry.end)?.getClientRects() || [])]
      .some(r => event.clientX >= r.left && event.clientX <= r.right && event.clientY >= r.top && event.clientY <= r.bottom));
    if (!hit) { clearFocus(); return; }
    if (tipAnchor?.id === hit.id && !tip.hidden) return;
    clearTimeout(hoverDelay);
    hoverDelay = setTimeout(() => {
    focusId = hit.id;
    tipAnchor = {id:hit.id};
    tip.textContent = '主体'+hit.id+' · '+entries.filter(e => e.id === hit.id).length+'处' +
      (definitions.has(hit.id) ? '\n'+definitions.get(hit.id) : '\n当前稿件未找到定义');
    tip.style.whiteSpace = 'pre-line';
    window.R2VProofread?.addDefinitionMedia(tip, definitions.get(hit.id));
    tip.hidden = false;
    const {width,height}=tip.getBoundingClientRect();
    tip.style.left=Math.max(8,Math.min(event.clientX+8,innerWidth-width-8))+'px';
    tip.style.top=Math.max(8,event.clientY+height+12<innerHeight?event.clientY+8:event.clientY-height-8)+'px';
    repaint();
    }, 300);
  }
  function updateTracking() {
    const button = document.getElementById('subject-tracking');
    if (button) { button.hidden = !locked; button.textContent = '主体'+locked+' · '+entries.filter(e => e.id === locked).length+'处 · 解除'; }
  }
  function mountButton() {
    if (document.getElementById('subject-colors-toggle')) return;
    const host = document.querySelector('.pf-bar, #t2v-controls .t2v-meta');
    if (!host) return;
    const button = document.createElement('button');
    button.id = 'subject-colors-toggle'; button.type = 'button'; button.className = 'btn';
    function label() { button.textContent = enabled ? '主体配色：开' : '主体配色：关'; }
    button.onclick = () => { enabled = !enabled; localStorage.setItem('pearcy.subject-colors',enabled?'on':'off'); locked = focusId = null; tip.hidden = true; label(); repaint(); };
    const menu = document.createElement('details');
    menu.className = 'topmenu manuscript-options';
    const summary = document.createElement('summary');
    summary.textContent = '⋯';
    summary.setAttribute('aria-label', '文稿校对设置');
    const list = document.createElement('div');
    list.className = 'menulist';
    for (const id of ['pf-toggle', 'pf-rules']) {
      const control = document.getElementById(id);
      if (control) list.append(control);
    }
    list.append(button);
    menu.append(summary, list);
    host.append(menu); label();
    const tracking = document.createElement('button');
    tracking.id = 'subject-tracking'; tracking.type = 'button'; tracking.className = 'btn';
    tracking.onclick = () => { locked = focusId = null; tip.hidden = true; repaint(); updateTracking(); };
    host.append(tracking); updateTracking();
  }
  document.addEventListener('mousemove',hover,{passive:true});
  document.addEventListener('click',event => {
    if (event.metaKey || event.ctrlKey || !event.target.closest?.(selector)) return;
    if (!getSelection()?.isCollapsed) return;
    const hit = entries.find(entry => entry.area.contains(event.target) &&
      [...(rangeAt(entry.flat,entry.start,entry.end)?.getClientRects() || [])].some(r =>
        event.clientX >= r.left && event.clientX <= r.right && event.clientY >= r.top && event.clientY <= r.bottom));
    if (enabled) {
      locked = !hit || locked === hit.id ? null : hit.id;
      focusId = locked; tip.hidden = true; repaint(); updateTracking();
    }
  });
  document.addEventListener('keydown',event => {
    if (event.key === 'Escape' || (event.target.closest?.(selector) && event.key.length === 1)) {
      clearTimeout(hoverDelay);
      pendingScene = null;
      if (event.key === 'Escape') locked = null;
      focusId = locked; tip.hidden = true; repaint(); updateTracking();
    }
  });
  document.addEventListener('input',event => { if (event.target.closest?.(selector)) schedule(); },true);
  document.addEventListener('compositionstart',() => { composing = true; layer.replaceChildren(); clearNativeHighlights(); },true);
  document.addEventListener('compositionend',() => { composing = false; schedule(); },true);
  document.addEventListener('scroll',() => { clearTimeout(hoverDelay); clearTimeout(hideDelay); pendingScene = tipAnchor = null; tip.hidden = true; repaint(); },true);
  window.addEventListener?.('resize',repaint);
  new MutationObserver(records => {
    if (records.some(r => (r.type === 'attributes' && r.target.closest('#review') && r.target.querySelector(selector)) || (r.target.nodeType === 1 ? r.target : r.target.parentElement)?.closest?.(selector) || [...r.addedNodes,...r.removedNodes].some(n => n.nodeType === 1 && (n.matches?.(selector) || n.querySelector?.(selector))))) schedule();
  }).observe(document.body,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['hidden']});
  refresh();
})();
