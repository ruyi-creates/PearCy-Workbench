/* T2V 标注/质检工作模式：4 v1 只读来源、6 v2 独立编辑、质检意见独立。
 *
 * 复核 DOC-01：面板不得自建一套模式状态。真实文稿只有 docMode 一份：
 *   标注工作稿 ↔ docMode='sections'（基于机标）
 *   质检工作稿 ↔ docMode='markc'  （基于人标/标C）
 * 由 t2v.js 的 isAlternate() 决定落到 sections 还是 alternate_sections；
 * mark_c_sections 只作来源原稿，任何路径都不写它。
 * 切换前必须把当前工作稿落盘；保存失败不得静默切换，避免新稿覆盖旧稿。
 */
(() => {
  'use strict';
  const root = window;
  const doc = root.document;
  if (!doc || !root.R2VRichText) return;

  const SECTIONS = ['基调', '场景', '主体', '画面元素', '总结', '自然指令'];
  const V1_NAMES = ['风格特点', '内容总结', '动态描述', '静态描述'];
  const MODE_DOC = {annotate: 'sections', quality: 'markc'};
  let currentId = null;
  let opinionTimer = null;
  let switching = false;

  function task() {
    // 真实页面里 task 是顶层 const，不挂 window；必须走 review.html 暴露的 r2vTask。
    if (typeof root.r2vTask === 'function') return root.r2vTask();
    if (typeof root.task === 'function') return root.task();
    return null;
  }
  /* 模式永远从真实 docMode 反推，保证面板说的就是文稿正在编辑的那一份。 */
  function currentMode() {
    const real = typeof root.r2vDocMode === 'function' ? root.r2vDocMode() : null;
    return real === 'markc' ? 'quality' : 'annotate';
  }
  function hasV2(owner) {
    const fields = owner?.t2v_v2_fields;
    return !!(fields && SECTIONS.some(name => String(fields[name] || '').trim()));
  }
  function status(text) {
    const node = doc.getElementById('t2v-wm-status');
    if (node) node.textContent = text;
  }

  function ensurePanel() {
    let panel = doc.getElementById('t2v-workmode');
    if (panel) return panel;
    panel = doc.createElement('div');
    panel.id = 't2v-workmode';
    panel.hidden = true;
    panel.innerHTML =
      '<div class="t2v-wm-head"><b>工作模式</b>' +
        '<span class="t2v-wm-hint" id="t2v-wm-current">—</span>' +
        '<button type="button" id="t2v-open-opinion-sticky" class="t2v-wm-sticky-btn" hidden>📝 质检意见贴</button></div>' +
      '<label class="t2v-wm-opinion" id="t2v-wm-opinion-label" hidden>质检意见' +
        '<textarea id="t2v-wm-opinion" rows="3" aria-label="质检意见" ' +
        'placeholder="记录本题质检意见、返修原因和需要核实的问题…"></textarea></label>' +
      '<div class="t2v-wm-status" id="t2v-wm-status" role="status"></div>';
    const host = doc.getElementById('review-tabs') || doc.body;
    host.after(panel);
    const stickyBtn = panel.querySelector('#t2v-open-opinion-sticky');
    if (stickyBtn) stickyBtn.addEventListener('click', () => root.__pearcyOpenOpinionSticky?.({focusEnd: true}));
    const opinion = panel.querySelector('#t2v-wm-opinion');
    opinion.addEventListener('input', () => {
      const owner = task();
      if (!owner) return;
      clearTimeout(opinionTimer);
      opinionTimer = setTimeout(() => persistOpinion(owner, opinion.value), 450);
    });
    return panel;
  }

  /* 原稿对照（v1 机标 / v2 人标）已合并到 t2v.js 的「原稿对照」面板，
     工作模式面板只保留当前模式状态与质检意见，不再嵌一套原稿折叠（§6.3）。 */

  /* 切换真实工作稿：先落盘、再换文稿、最后重绘。 */
  async function setMode(next, manual) {
    const owner = task();
    if (!owner || owner.project !== 't2v') return;
    if (next !== 'annotate' && next !== 'quality') return;
    const wanted = MODE_DOC[next];
    if (switching) return;
    if (typeof root.setDocMode !== 'function') {
      status('文稿切换通道未就绪，未改变当前工作稿。');
      return;
    }
    // 没有落盘通道就绝不能切：否则未保存的编辑会被下一次重绘静默丢弃。
    if (typeof root.flushSections !== 'function') {
      status('保存通道未就绪，未切换（避免丢失未保存内容）。');
      return;
    }
    if (typeof root.r2vDocMode === 'function' && root.r2vDocMode() === wanted) {
      render();
      return;
    }
    switching = true;
    try {
      status('正在保存当前工作稿…');
      // flushSections 会把主稿与备用稿的待保存内容一起写完；失败会抛错。
      await root.flushSections(owner.id);
      if (task()?.id !== owner.id) return;   // 保存期间已切题，不把旧稿切到新题
      // 切过去之前先把目标工作稿补齐：质检稿从当前标注稿深拷贝，标注稿从机标深拷贝。
      // 补不上（写盘失败）就不切，避免落到空槽位上。
      if (typeof root.ensureT2VWorkCopy === 'function') {
        await root.ensureT2VWorkCopy(owner, next);
        if (task()?.id !== owner.id) return;
      }
      root.setDocMode(wanted);
      if (manual) root.note?.(next === 'quality' ? '已切换到质检工作稿' : '已切换到标注工作稿');
    } catch (error) {
      status('当前工作稿保存失败，未切换：' + (error?.message || '请重试保存'));
      return;
    } finally {
      switching = false;
    }
    render();
  }

  async function persistOpinion(owner, text) {
    const node = doc.getElementById('t2v-wm-status');
    try {
      await root.api('save_quality_document', {
        task: owner.id,
        document: {...(owner.quality_document || {text: '', runs: []}), opinion: text},
      });
      if (node) node.textContent = '质检意见已保存';
      if (typeof owner.t2v_quality_opinion === 'string') owner.t2v_quality_opinion = text;
    } catch (error) {
      if (node) node.textContent = '质检意见保存失败：' + error.message;
    }
  }

  function render() {
    const owner = task();
    const panel = doc.getElementById('t2v-workmode');
    if (!panel) return;
    if (!owner || owner.project !== 't2v' || !owner.t2v_v1_fields) {
      panel.hidden = true;
      return;
    }
    currentId = owner.id;
    const mode = currentMode();
    panel.hidden = false;
    // 状态标签：告诉用户当前是哪个工作稿。切换入口只在顶部「文稿核对」页签。
    const currentLabel = panel.querySelector('#t2v-wm-current');
    if (currentLabel) currentLabel.textContent = mode === 'quality' ? '质检工作稿' : '标注工作稿';
    const opinionWrap = panel.querySelector('#t2v-wm-opinion-label');
    const hasSticky = !!(doc.getElementById('opinion-sticky') || doc.getElementById('opinion-sticky-pill'));
    opinionWrap.hidden = hasSticky || mode !== 'quality';
    const stickyBtn = panel.querySelector('#t2v-open-opinion-sticky');
    if (stickyBtn) stickyBtn.hidden = !hasSticky || mode !== 'quality';
    const opinion = panel.querySelector('#t2v-wm-opinion');
    const stored = owner.t2v_quality_opinion ?? owner.quality_document?.opinion ?? '';
    if (doc.activeElement !== opinion && opinion.value !== stored) opinion.value = stored;
    if (mode === 'quality') {
      const stickyOpinion = doc.getElementById('quality-opinion');
      if (stickyOpinion && doc.activeElement !== stickyOpinion && stickyOpinion.value !== stored) {
        stickyOpinion.value = stored;
        root.__pearcySyncOpinionCount?.();
      }
    }
    // 状态文字只说当前真实文稿，不再声称「已切换」而实际没换。
    if (mode === 'quality') {
      status(hasV2(owner)
        ? '当前在质检工作稿（人标基础上修改）；标注原稿只读，质检意见单独保存。'
        : '当前在质检工作稿（本题无独立人标来源，基于机标另存一份）；质检意见单独保存。');
    } else {
      status('当前在标注工作稿（机标基础上填写）；无质检意见输入框。');
    }
  }

  root.R2VT2VWorkMode = {
    mode: currentMode,
    set: setMode,
    render,
    hasV2,
    docModeFor: kind => MODE_DOC[kind] || 'sections',
    onStickyOpinionInput(text) {
      const owner = task();
      if (!owner || owner.project !== 't2v' || currentMode() !== 'quality') return;
      const legacy = doc.getElementById('t2v-wm-opinion');
      if (legacy && legacy.value !== text) legacy.value = text;
      clearTimeout(opinionTimer);
      opinionTimer = setTimeout(() => persistOpinion(owner, text), 450);
    },
    persistOpinion,
    SECTIONS, V1_NAMES,
  };

  // 接到既有 renderDocs 之后，不改动内部逻辑。
  const previousRender = root.renderDocs;
  root.renderDocs = function () {
    try { previousRender?.apply(this, arguments); } finally { render(); }
  };
  if (doc.readyState === 'loading') {
    doc.addEventListener('DOMContentLoaded', () => { ensurePanel(); render(); });
  } else {
    ensurePanel();
    render();
  }
})();
