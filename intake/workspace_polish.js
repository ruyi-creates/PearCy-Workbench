/* v4.7.0 工作台打磨：意见侧栏、偏好记忆、统一保存屏障、恢复检查点与入口。
   只做增量控制，不改已确认的富文本颜色编码与复制格式。 */
(() => {
  'use strict';
  const PREF = location.pathname + 'prefs';
  const prefs = { autoGrab:false, fineOn:false, opinionSide:false, listCollapsed:false, refPinned:false, templateId:'' };

  async function loadPrefs(){
    try {
      const r = await clientFetch(PREF);
      if (r.ok) Object.assign(prefs, await r.json());
    } catch (_) {}
  }
  function savePref(patch){
    Object.assign(prefs, patch);
    clientFetch(PREF, { method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(patch), keepalive:true }).catch(() => {});
  }

  function taskLabel(id){
    const list = [...(tasks || []), ...(snapshot.archived_tasks || []), ...(snapshot.trashed_tasks || [])];
    const owner = list.find(item => item.id === id);
    if (!owner) return id;
    return owner.display || owner.row || owner.sample || id;
  }

  /* ---------------- 质检意见可拖动对照浮窗与灵动胶囊 ---------------- */
  const STICKY_KEY = 'pearcy.opinionStickyBox';
  const PILL_KEY = 'pearcy.opinionPillPos';
  const DIFF_OPEN_KEY = 'pearcy.opinionDiffOpen';
  const PHRASES_KEY = 'pearcy.opinionPhrases';
  const DEFAULT_PHRASES = ['运镜方向有误', '主体标签漏引', '秒数与画面不符', '漏写声音/配乐', '颜色表述不具体', '补充画面细节'];
  let sideOn = false;
  let diffOpen = true;
  let lastDiffCount = 0;
  let diffRefreshTimer = null;
  let suppressPillClick = false;
  try { diffOpen = localStorage.getItem(DIFF_OPEN_KEY) !== '0'; } catch (_) {}

  function loadPhrases(){
    try {
      const saved = JSON.parse(localStorage.getItem(PHRASES_KEY) || 'null');
      if (Array.isArray(saved) && saved.length) return saved.filter(s => typeof s === 'string' && s.trim());
    } catch (_) {}
    return [...DEFAULT_PHRASES];
  }
  function savePhrases(list){
    try { localStorage.setItem(PHRASES_KEY, JSON.stringify(list)); } catch (_) {}
  }
  function computeMachineOverlap(){
    const owner = typeof task === 'function' ? task() : null;
    if (!owner) return null;
    const machine = String(owner.machine || owner.machine_annotation || '').replace(/\s+/g, '');
    if (!machine) return null;
    const currRaw = owner.project === 't2v'
      ? Object.values(typeof sectionValues === 'function' ? sectionValues(owner) : (owner.alternate_sections || owner.tv2_sections || {})).join('')
      : (typeof window.__r2vQualityCurrentText === 'function' ? window.__r2vQualityCurrentText() : (owner.quality_document?.text || ''));
    const curr = String(currRaw || '').replace(/\s+/g, '');
    if (!curr) return null;
    // Fast 3-gram Jaccard/Dice overlap for instant UI feedback without blocking
    if (machine === curr) return 100;
    const grams = s => {
      const set = new Set();
      for (let i = 0; i <= s.length - 3; i++) set.add(s.slice(i, i + 3));
      return set;
    };
    const a = grams(machine), b = grams(curr);
    if (!a.size || !b.size) return null;
    let hit = 0;
    for (const g of b) if (a.has(g)) hit++;
    return Math.round((2 * hit) / (a.size + b.size) * 100);
  }
  function renderPhrases(){
    const bar = document.getElementById('opinion-phrases');
    if (!bar) return;
    bar.replaceChildren();
    const list = loadPhrases();
    for (const phrase of list) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'op-phrase-chip';
      btn.textContent = phrase;
      btn.title = '点击插入；右键删除';
      btn.onclick = () => {
        const opinion = document.getElementById('quality-opinion');
        if (!opinion) return;
        const start = opinion.selectionStart ?? opinion.value.length;
        const end = opinion.selectionEnd ?? opinion.value.length;
        const before = opinion.value.slice(0, start), after = opinion.value.slice(end);
        const sep = before && !/[\s，。：；\n]$/.test(before) ? '，' : '';
        opinion.value = before + sep + phrase + after;
        const pos = (before + sep + phrase).length;
        opinion.dispatchEvent(new Event('input', { bubbles: true }));
        opinion.focus();
        try { opinion.setSelectionRange(pos, pos); } catch (_) {}
      };
      btn.oncontextmenu = ev => {
        ev.preventDefault();
        const next = loadPhrases().filter(x => x !== phrase);
        savePhrases(next.length ? next : DEFAULT_PHRASES);
        renderPhrases();
      };
      bar.append(btn);
    }
    const add = document.createElement('button');
    add.type = 'button';
    add.className = 'op-phrase-chip op-phrase-add';
    add.textContent = '+ 短语';
    add.title = '新增常用质检意见短语';
    add.onclick = () => {
      const val = (prompt('新增常用质检短语（右键任意短语可删除）：') || '').trim();
      if (!val) return;
      const next = loadPhrases();
      if (!next.includes(val)) next.push(val);
      savePhrases(next);
      renderPhrases();
    };
    bar.append(add);
  }

  function loadJson(key){
    try {
      const raw = JSON.parse(localStorage.getItem(key) || 'null');
      if (raw && typeof raw === 'object') return raw;
    } catch (_) {}
    return null;
  }
  function saveJson(key, value){
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) {}
  }
  function clampStickyBox(raw){
    const vw = Math.max(320, innerWidth || 1200);
    const vh = Math.max(300, innerHeight || 800);
    const minW = 280, minH = 210;
    const maxW = Math.min(680, vw - 24);
    const maxH = Math.min(680, vh - 56);
    const width = Math.max(minW, Math.min(maxW, Number(raw?.width) || 380));
    const height = Math.max(minH, Math.min(maxH, Number(raw?.height) || 390));
    const defaultLeft = Math.max(12, vw - width - 22);
    const defaultTop = Math.max(64, vh - height - 76);
    const left = Math.max(8, Math.min(vw - width - 8, Number.isFinite(Number(raw?.left)) ? Number(raw.left) : defaultLeft));
    const top = Math.max(48, Math.min(vh - Math.min(height, 120) - 8, Number.isFinite(Number(raw?.top)) ? Number(raw.top) : defaultTop));
    return { left: Math.round(left), top: Math.round(top), width: Math.round(width), height: Math.round(height) };
  }
  function clampPillPos(raw, pillEl){
    const vw = Math.max(320, innerWidth || 1200);
    const vh = Math.max(300, innerHeight || 800);
    const w = Math.max(84, pillEl?.offsetWidth || 126);
    const h = Math.max(28, pillEl?.offsetHeight || 32);
    const defaultLeft = Math.max(12, vw - w - 22);
    const defaultTop = 66;
    const left = Math.max(8, Math.min(vw - w - 8, Number.isFinite(Number(raw?.left)) ? Number(raw.left) : defaultLeft));
    const top = Math.max(60, Math.min(vh - h - 10, Number.isFinite(Number(raw?.top)) ? Number(raw.top) : defaultTop));
    return { left: Math.round(left), top: Math.round(top) };
  }

  function splitLines(text){
    return String(text || '').replace(/\r\n?/g, '\n').split('\n').map(s => s.trim()).filter(Boolean);
  }
  function parseMarkdownSections(text){
    const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
    const sections = [];
    let curName = '正文', curLines = [];
    for (const raw of lines) {
      const m = raw.match(/^\s*#{1,3}\s+(.+?)\s*$/);
      if (m) {
        if (curLines.length || sections.length) sections.push({ name: curName, lines: curLines });
        curName = m[1].trim();
        curLines = [];
      } else if (raw.trim()) {
        curLines.push(raw.trim());
      }
    }
    if (curLines.length || !sections.length) sections.push({ name: curName, lines: curLines });
    return sections;
  }
  function extractLocation(line, sectionName){
    const m = String(line || '').match(/(?:第\s*\d+(?:\.\d+)?(?:\s*[-–~至]\s*\d+(?:\.\d+)?)?\s*秒|\d+(?:\.\d+)?\s*[-–~]\s*\d+(?:\.\d+)?\s*秒|\d{1,2}:\d{2})/);
    const sec = sectionName && sectionName !== '正文' ? sectionName : '';
    if (m && sec) return m[0].replace(/\s+/g, '') + ' · ' + sec;
    if (m) return m[0].replace(/\s+/g, '');
    return sec || '正文';
  }
  function clipChange(a, b){
    if (a === b) return null;
    let p = 0;
    const minLen = Math.min(a.length, b.length);
    while (p < minLen && a[p] === b[p]) p++;
    let s = 0;
    while (s < minLen - p && a[a.length - 1 - s] === b[b.length - 1 - s]) s++;
    const ctx = 16;
    const aStart = Math.max(0, p - ctx);
    const aEnd = Math.min(a.length, a.length - s + ctx);
    const bStart = Math.max(0, p - ctx);
    const bEnd = Math.min(b.length, b.length - s + ctx);
    const trimSpan = (str, st, en) => {
      let piece = str.slice(st, en);
      if (piece.length > 72) piece = piece.slice(0, 70) + '…';
      return (st > 0 ? '…' : '') + piece + (en < str.length ? '…' : '');
    };
    return {
      before: trimSpan(a, aStart, aEnd),
      after: trimSpan(b, bStart, bEnd),
      anchor: b.slice(bStart, Math.min(b.length, bStart + 22)),
    };
  }
  function diffLineArrays(oldLines, newLines, sectionName, out){
    const m = oldLines.length, n = newLines.length;
    if (!m && !n) return;
    if (m * n > 25000) {
      const len = Math.max(m, n);
      for (let i = 0; i < len && out.length < 30; i++) {
        const a = oldLines[i] || '', b = newLines[i] || '';
        if (a === b) continue;
        if (!a) out.push({ kind: 'add', loc: extractLocation(b, sectionName), before: '', after: b.slice(0, 72), anchor: b.slice(0, 22) });
        else if (!b) out.push({ kind: 'del', loc: extractLocation(a, sectionName), before: a.slice(0, 72), after: '', anchor: '' });
        else {
          const c = clipChange(a, b);
          if (c) out.push({ kind: 'mod', loc: extractLocation(b || a, sectionName), ...c });
        }
      }
      return;
    }
    const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
    for (let i = m - 1; i >= 0; i--) {
      for (let j = n - 1; j >= 0; j--) {
        dp[i][j] = oldLines[i] === newLines[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    const ops = [];
    let i = 0, j = 0;
    while (i < m || j < n) {
      if (i < m && j < n && oldLines[i] === newLines[j]) { i++; j++; }
      else if (i < m && (j === n || dp[i + 1][j] >= dp[i][j + 1])) { ops.push({ t: 'del', v: oldLines[i++] }); }
      else { ops.push({ t: 'add', v: newLines[j++] }); }
    }
    for (let k = 0; k < ops.length && out.length < 30; ) {
      const dels = [], adds = [];
      while (k < ops.length && ops[k].t === 'del') dels.push(ops[k++].v);
      while (k < ops.length && ops[k].t === 'add') adds.push(ops[k++].v);
      const pairs = Math.min(dels.length, adds.length);
      for (let p = 0; p < pairs && out.length < 30; p++) {
        const c = clipChange(dels[p], adds[p]);
        if (c) out.push({ kind: 'mod', loc: extractLocation(adds[p] || dels[p], sectionName), ...c });
      }
      for (let p = pairs; p < dels.length && out.length < 30; p++) {
        const txt = dels[p].length > 72 ? dels[p].slice(0, 70) + '…' : dels[p];
        out.push({ kind: 'del', loc: extractLocation(dels[p], sectionName), before: txt, after: '', anchor: '' });
      }
      for (let p = pairs; p < adds.length && out.length < 30; p++) {
        const txt = adds[p].length > 72 ? adds[p].slice(0, 70) + '…' : adds[p];
        out.push({ kind: 'add', loc: extractLocation(adds[p], sectionName), before: '', after: txt, anchor: adds[p].slice(0, 22) });
      }
    }
  }
  function computeOriginDiffs(){
    const owner = typeof task === 'function' ? task() : null;
    if (!owner) return [];
    const diffs = [];
    if (owner.project === 't2v') {
      const names = ['基调', '场景', '主体', '画面元素', '总结', '自然指令'];
      const orig = owner.mark_c_sections || owner.machine_sections || {};
      const curr = typeof sectionValues === 'function' ? sectionValues(owner) : (owner.alternate_sections || owner.tv2_sections || {});
      for (const name of names) {
        diffLineArrays(splitLines(orig[name]), splitLines(curr[name]), name, diffs);
      }
      return diffs;
    }
    const baseText = owner.caption || owner.existing_caption || owner.machine || '';
    const currText = typeof window.__r2vQualityCurrentText === 'function'
      ? window.__r2vQualityCurrentText()
      : (owner.quality_document?.text || '');
    if (!baseText.trim() || !currText.trim() || baseText.replace(/\r\n?/g, '\n').trim() === currText.replace(/\r\n?/g, '\n').trim()) {
      return [];
    }
    const oldSecs = parseMarkdownSections(baseText);
    const newSecs = parseMarkdownSections(currText);
    const oldMap = new Map(oldSecs.map(s => [s.name, s.lines]));
    const seen = new Set();
    for (const sec of newSecs) {
      seen.add(sec.name);
      diffLineArrays(oldMap.get(sec.name) || [], sec.lines, sec.name, diffs);
    }
    for (const sec of oldSecs) {
      if (!seen.has(sec.name)) diffLineArrays(sec.lines, [], sec.name, diffs);
    }
    return diffs;
  }

  function scrollEditorToAnchor(anchor){
    if (!anchor) return;
    const area = document.getElementById('quality-page');
    if (area && !area.hidden) {
      const full = area.textContent || '';
      const idx = full.indexOf(anchor);
      if (idx >= 0) {
        const ratio = idx / Math.max(1, full.length);
        area.scrollTop = Math.max(0, Math.round(area.scrollHeight * ratio - area.clientHeight * 0.28));
      }
    }
  }
  function insertDiffIntoOpinion(item){
    const opinion = document.getElementById('quality-opinion');
    if (!opinion) return;
    const prefix = item.loc ? (item.loc + '：') : '';
    const line = item.kind === 'mod'
      ? `${prefix}原稿「${item.before}」改为「${item.after}」，原因：`
      : item.kind === 'add'
        ? `${prefix}补充「${item.after}」，原因：`
        : `${prefix}删去原稿「${item.before}」，原因：`;
    const cur = opinion.value.trimEnd();
    opinion.value = cur ? (cur + '\n' + line) : line;
    opinion.dispatchEvent(new Event('input', { bubbles: true }));
    opinion.focus();
    opinion.scrollTop = opinion.scrollHeight;
    const end = opinion.value.length;
    try { opinion.setSelectionRange(end, end); } catch (_) {}
  }

  function renderOriginDiffs(){
    const wrap = document.getElementById('opinion-diff-wrap');
    const list = document.getElementById('opinion-diff-list');
    const toggle = document.getElementById('opinion-diff-toggle');
    const diffs = opinionAvailable() ? computeOriginDiffs() : [];
    lastDiffCount = diffs.length;
    if (toggle) {
      toggle.textContent = diffs.length ? (`对照 ${diffs.length}`) : '对照';
      toggle.setAttribute('aria-expanded', String(diffOpen));
      toggle.classList.toggle('active', diffOpen);
    }
    if (wrap && list) {
      wrap.hidden = !diffOpen;
      list.replaceChildren();
      if (!diffs.length) {
        const empty = document.createElement('div');
        empty.className = 'op-diff-empty';
        empty.textContent = '暂未检测到与标注原稿的改动';
        list.append(empty);
      } else {
        for (const item of diffs) {
          const row = document.createElement('div');
          row.className = 'op-diff-item';
          const top = document.createElement('div');
          top.className = 'op-diff-top';
          const loc = document.createElement('span');
          loc.className = 'op-diff-loc';
          loc.textContent = item.loc;
          const addBtn = document.createElement('button');
          addBtn.type = 'button';
          addBtn.className = 'op-diff-insert';
          addBtn.textContent = '+ 记入';
          addBtn.title = '一键带入下方质检意见';
          addBtn.onclick = ev => { ev.stopPropagation(); insertDiffIntoOpinion(item); };
          top.append(loc, addBtn);
          const body = document.createElement('div');
          body.className = 'op-diff-body';
          if (item.before) {
            const del = document.createElement('del');
            del.textContent = item.before;
            body.append(del);
          }
          if (item.before && item.after) {
            const arrow = document.createElement('span');
            arrow.className = 'op-diff-arrow';
            arrow.textContent = ' → ';
            body.append(arrow);
          }
          if (item.after) {
            const ins = document.createElement('ins');
            ins.textContent = item.after;
            body.append(ins);
          }
          row.append(top, body);
          row.onclick = () => scrollEditorToAnchor(item.anchor);
          list.append(row);
        }
      }
    }
    syncOpinionCount();
  }
  function scheduleDiffRefresh(){
    clearTimeout(diffRefreshTimer);
    diffRefreshTimer = setTimeout(renderOriginDiffs, 260);
  }

  function syncOpinionCount(){
    const opinion = document.getElementById('quality-opinion');
    const len = (opinion?.value || '').trim().length;
    const countEl = document.getElementById('opinion-char-count');
    const overlap = computeMachineOverlap();
    if (countEl) {
      const parts = [];
      if (len) parts.push(len + ' 字');
      if (overlap !== null) parts.push('机标重合 ' + overlap + '%');
      countEl.textContent = parts.join(' · ');
      countEl.classList.toggle('is-warn', overlap !== null && overlap >= 75);
    }
    const pill = document.getElementById('opinion-sticky-pill');
    if (pill) {
      let label = '质检意见';
      if (lastDiffCount && len) label = `意见 · ${lastDiffCount}改 · ${len}字`;
      else if (lastDiffCount) label = `意见 · ${lastDiffCount}处改动`;
      else if (len) label = `意见 · ${len}字`;
      const textSpan = pill.querySelector('.op-pill-text');
      if (textSpan) textSpan.textContent = label;
      else pill.textContent = label;
      pill.classList.toggle('has-content', len > 0 || lastDiffCount > 0);
    }
  }
  window.__pearcySyncOpinionCount = syncOpinionCount;
  window.__pearcyRefreshOpinionDiff = renderOriginDiffs;

  function applyStickyGeometry(){
    const sticky = document.getElementById('opinion-sticky');
    if (sticky) {
      const box = clampStickyBox(loadJson(STICKY_KEY));
      sticky.style.left = box.left + 'px';
      sticky.style.top = box.top + 'px';
      sticky.style.width = box.width + 'px';
      sticky.style.height = box.height + 'px';
    }
    const pill = document.getElementById('opinion-sticky-pill');
    if (pill) {
      const pos = clampPillPos(loadJson(PILL_KEY), pill);
      pill.style.left = pos.left + 'px';
      pill.style.top = pos.top + 'px';
      pill.style.right = 'auto';
      pill.style.bottom = 'auto';
    }
  }

  function ensureSticky(){
    let sticky = document.getElementById('opinion-sticky');
    let pill = document.getElementById('opinion-sticky-pill');
    const opinion = document.getElementById('quality-opinion');
    if (!opinion) return null;
    if (!sticky) {
      sticky = document.createElement('aside');
      sticky.id = 'opinion-sticky';
      sticky.hidden = true;
      sticky.setAttribute('role', 'region');
      sticky.setAttribute('aria-label', '质检意见浮窗');
      const head = document.createElement('div');
      head.className = 'opinion-sticky-head';
      head.title = '按住拖动浮窗位置';
      const grip = document.createElement('span');
      grip.className = 'op-grip';
      grip.setAttribute('aria-hidden', 'true');
      grip.textContent = '⋮⋮';
      const title = document.createElement('span');
      title.className = 'opinion-sticky-title';
      title.textContent = '质检意见';
      const count = document.createElement('span');
      count.id = 'opinion-char-count';
      count.className = 'opinion-sticky-count';
      const actions = document.createElement('div');
      actions.className = 'opinion-sticky-actions';
      const diffBtn = document.createElement('button');
      diffBtn.type = 'button';
      diffBtn.id = 'opinion-diff-toggle';
      diffBtn.textContent = '对照';
      diffBtn.title = '展开或折叠标注原稿改动对照';
      diffBtn.onclick = () => {
        diffOpen = !diffOpen;
        try { localStorage.setItem(DIFF_OPEN_KEY, diffOpen ? '1' : '0'); } catch (_) {}
        renderOriginDiffs();
      };
      const minBtn = document.createElement('button');
      minBtn.type = 'button';
      minBtn.id = 'opinion-sticky-min';
      minBtn.textContent = '收起';
      minBtn.title = '收起为可拖动小胶囊';
      minBtn.onclick = () => { sideOn = false; savePref({opinionSide: false}); applySide(); };
      actions.append(diffBtn, minBtn);
      head.append(grip, title, count, actions);

      const diffWrap = document.createElement('div');
      diffWrap.id = 'opinion-diff-wrap';
      diffWrap.className = 'opinion-diff-wrap';
      const diffList = document.createElement('div');
      diffList.id = 'opinion-diff-list';
      diffList.className = 'opinion-diff-list';
      diffWrap.append(diffList);

      const phrasesBar = document.createElement('div');
      phrasesBar.id = 'opinion-phrases';
      phrasesBar.className = 'opinion-phrases';

      const resize = document.createElement('div');
      resize.className = 'opinion-sticky-resize';
      resize.title = '拖动调整大小';
      sticky.append(head, diffWrap, phrasesBar, opinion, resize);
      document.body.append(sticky);
      opinion.hidden = false;
      renderPhrases();

      head.addEventListener('pointerdown', ev => {
        if (ev.button !== 0 || ev.target.closest('button')) return;
        ev.preventDefault();
        const rect = sticky.getBoundingClientRect();
        const startX = ev.clientX, startY = ev.clientY;
        const onMove = mv => {
          const next = clampStickyBox({
            left: rect.left + (mv.clientX - startX),
            top: rect.top + (mv.clientY - startY),
            width: rect.width,
            height: rect.height,
          });
          sticky.style.left = next.left + 'px';
          sticky.style.top = next.top + 'px';
        };
        const onUp = () => {
          removeEventListener('pointermove', onMove, true);
          removeEventListener('pointerup', onUp, true);
          const done = sticky.getBoundingClientRect();
          saveJson(STICKY_KEY, clampStickyBox({ left: done.left, top: done.top, width: done.width, height: done.height }));
        };
        addEventListener('pointermove', onMove, true);
        addEventListener('pointerup', onUp, true);
      });

      resize.addEventListener('pointerdown', ev => {
        if (ev.button !== 0) return;
        ev.preventDefault();
        const rect = sticky.getBoundingClientRect();
        const startX = ev.clientX, startY = ev.clientY;
        const onMove = mv => {
          const next = clampStickyBox({
            left: rect.left,
            top: rect.top,
            width: rect.width + (mv.clientX - startX),
            height: rect.height + (mv.clientY - startY),
          });
          sticky.style.width = next.width + 'px';
          sticky.style.height = next.height + 'px';
        };
        const onUp = () => {
          removeEventListener('pointermove', onMove, true);
          removeEventListener('pointerup', onUp, true);
          const done = sticky.getBoundingClientRect();
          saveJson(STICKY_KEY, clampStickyBox({ left: done.left, top: done.top, width: done.width, height: done.height }));
        };
        addEventListener('pointermove', onMove, true);
        addEventListener('pointerup', onUp, true);
      });
    }
    const sideCopy = document.getElementById('copy-side-opinion');
    const minBtn = document.getElementById('opinion-sticky-min');
    if (sideCopy && minBtn && sideCopy.parentElement !== minBtn.parentElement) {
      sideCopy.hidden = false;
      minBtn.before(sideCopy);
    }
    if (!pill) {
      pill = document.createElement('button');
      pill.type = 'button';
      pill.id = 'opinion-sticky-pill';
      pill.hidden = true;
      pill.title = '轻点展开质检意见；按住可拖动位置';
      pill.innerHTML = '<i class="op-dot" aria-hidden="true"></i><span class="op-pill-text">质检意见</span>';
      pill.addEventListener('pointerdown', ev => {
        if (ev.button !== 0) return;
        const rect = pill.getBoundingClientRect();
        const startX = ev.clientX, startY = ev.clientY;
        let moved = false;
        const onMove = mv => {
          const dx = mv.clientX - startX, dy = mv.clientY - startY;
          if (!moved && Math.hypot(dx, dy) <= 4) return;
          moved = true;
          const pos = clampPillPos({ left: rect.left + dx, top: rect.top + dy }, pill);
          pill.style.left = pos.left + 'px';
          pill.style.top = pos.top + 'px';
          pill.style.right = 'auto';
          pill.style.bottom = 'auto';
        };
        const onUp = () => {
          removeEventListener('pointermove', onMove, true);
          removeEventListener('pointerup', onUp, true);
          if (moved) {
            suppressPillClick = true;
            const done = pill.getBoundingClientRect();
            saveJson(PILL_KEY, clampPillPos({ left: done.left, top: done.top }, pill));
            setTimeout(() => { suppressPillClick = false; }, 0);
          }
        };
        addEventListener('pointermove', onMove, true);
        addEventListener('pointerup', onUp, true);
      });
      pill.onclick = () => {
        if (suppressPillClick) { suppressPillClick = false; return; }
        sideOn = true;
        savePref({opinionSide: true});
        applySide();
      };
      document.body.append(pill);
    }
    return { sticky, pill, opinion };
  }

  function opinionAvailable(){
    if (typeof page !== 'undefined' && page !== 'review') return false;
    const owner = typeof task === 'function' ? task() : null;
    if (!owner) return false;
    if (owner.project !== 't2v') return true;
    return typeof docMode !== 'undefined' && docMode === 'markc';
  }

  function applySide(){
    const region = document.getElementById('r2v-quality');
    const ui = ensureSticky();
    const available = opinionAvailable();
    const want = sideOn && available;
    if (region) {
      region.classList.remove('side-opinion');
      region.removeAttribute('data-opinion-only');
    }
    const qualityPage = document.getElementById('quality-page');
    if (qualityPage && region && !region.hidden) qualityPage.hidden = false;
    if (ui) {
      ui.sticky.hidden = !want;
      ui.opinion.hidden = false;
      ui.pill.hidden = !available || want;
      if (available) {
        renderOriginDiffs();
        applyStickyGeometry();
      }
    }
    const toggle = document.getElementById('quality-side-toggle');
    if (toggle) {
      toggle.setAttribute('aria-pressed', String(want));
      toggle.textContent = want ? '收起意见' : '质检意见';
      toggle.hidden = !available;
    }
  }

  window.__pearcyOpenOpinionSticky = (opts = {}) => {
    sideOn = true;
    savePref({opinionSide: true});
    applySide();
    if (opts.focusEnd) {
      const opinion = document.getElementById('quality-opinion');
      if (opinion) {
        opinion.focus();
        opinion.scrollTop = opinion.scrollHeight;
        const end = opinion.value.length;
        try { opinion.setSelectionRange(end, end); } catch (_) {}
      }
    }
  };

  function installToggle(){
    ensureSticky();
    const region = document.getElementById('r2v-quality');
    if (!region || document.getElementById('quality-side-toggle')) return;
    const footer = region.querySelector('.quality-footer');
    if (!footer) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.id = 'quality-side-toggle';
    button.textContent = '质检意见';
    button.setAttribute('aria-pressed', 'false');
    button.title = '展开或收起质检意见浮窗';
    button.onclick = () => { sideOn = !sideOn; savePref({opinionSide: sideOn}); applySide(); };
    footer.append(button);
  }
  document.addEventListener('input', ev => {
    if (ev.target?.closest?.('#quality-page, #sections-doc')) scheduleDiffRefresh();
  }, true);

  /* ---------------- 统一保存屏障 ---------------- */
  let checkpointTimer = null;
  let checkpointWriting = Promise.resolve();

  async function writeCheckpoint(taskId, entry){
    if (!taskId || !entry) return null;
    const job = api('recovery_checkpoint', {
      task:taskId, kind:entry.kind, payload:entry.payload
    }).catch(() => null);
    checkpointWriting = job.catch(() => null);
    return checkpointWriting;
  }

  async function clearCheckpoints(taskId){
    if (!taskId) return;
    // 保存成功后再统一清一次：检查点若晚于保存请求抵达，也不会留下假「未落盘」。
    await Promise.all(['quality','sections','draft','markers'].map(kind =>
      requestAction('recovery_clear', { task:taskId, kind }).catch(() => null)));
  }

  async function flushAll(taskId){
    clearTimeout(checkpointTimer);
    // 计时器被清掉的那一刻，先把编辑器里的当前内容写成检查点：
    // 随后保存失败或断电时，最后几百毫秒的改动仍然找得回来。
    const owner = taskId && typeof tasks !== 'undefined'
      ? tasks.find(item => item.id === taskId) : null;
    if (owner) await writeCheckpoint(taskId, checkpointFor(owner));
    // 已发出的检查点先落地，再由后续正式保存清理，避免保存后又被旧检查点覆盖。
    try { await checkpointWriting; } catch (_) {}
    // 普通草稿、六栏、打点由现有保存链统一落盘；失败必须阻止后续动作。
    if (typeof flushDraft === 'function') {
      try { await flushDraft(); }
      catch (error) { throw Error('仍有稿件未保存：' + (error.message || error)); }
    }
    try {
      if (typeof window.__r2vQualityFlush === 'function') await window.__r2vQualityFlush(taskId);
    } catch (error) {
      throw Error('质检稿未保存：' + (error.message || error));
    }
    try {
      if (typeof flushSections === 'function') await flushSections(taskId);
    } catch (error) {
      throw Error('六章核对稿未保存：' + (error.message || error));
    }
    if (typeof persisting !== 'undefined' && persisting?.values) {
      try { await Promise.all([...persisting.values()]); }
      catch (error) { throw Error('稿件写入未完成：' + (error.message || error)); }
    }
    if ((typeof dirtyDrafts !== 'undefined' && dirtyDrafts.size) ||
        (typeof dirtyMarks !== 'undefined' && dirtyMarks.size) ||
        (typeof dirtySections !== 'undefined' && dirtySections.size)) {
      throw Error('仍有内容待保存，请等待保存完成后重试');
    }
    if(window.__r2vQualityDirty?.().some(id=>!taskId||id===taskId)){
      throw Error('质检稿仍在编辑，请稍后重试');
    }
    await clearCheckpoints(taskId);
  }

  const BARRIER = new Set([
    'task_archive','task_trash','task_purge','export_task','open_batch',
    'import_task','exit_app'
  ]);

  function askBarrier(error, allowForce){
    const hasConflict = typeof window.__r2vQualityHasConflict === 'function' && window.__r2vQualityHasConflict(current);
    return new Promise(resolve => {
      const body = '<h2>还有内容没保存</h2>' +
        '<p class="identity-hint">' + esc(String(error.message || error)) + '</p>' +
        '<div class="buttons"><button class="btn" id="bar-cancel">取消</button>' +
        '<button class="btn yellow" id="bar-retry">重试保存</button>' +
        (hasConflict ? '<button class="btn" id="bar-overwrite">以当前稿覆盖</button><button class="btn" id="bar-reload">重载磁盘稿</button>' : '') +
        (allowForce ? '<button class="btn" id="bar-force">强制退出（内容留在检查点）</button>' : '') +
        '</div>';
      showDialog(body, () => {
        document.getElementById('bar-cancel').onclick = () => { hideDialog(); resolve('cancel'); };
        document.getElementById('bar-retry').onclick = () => { hideDialog(); resolve('retry'); };
        const overwrite = document.getElementById('bar-overwrite');
        if (overwrite) overwrite.onclick = () => { hideDialog(); resolve('overwrite'); };
        const reloadBtn = document.getElementById('bar-reload');
        if (reloadBtn) reloadBtn.onclick = () => { hideDialog(); resolve('reload'); };
        const force = document.getElementById('bar-force');
        if (force) force.onclick = () => { hideDialog(); resolve('force'); };
      });
    });
  }

  async function forceExit(){
    try {
      const owner = current && tasks.find(item => item.id === current);
      if (owner) await writeCheckpoint(current, checkpointFor(owner));
    } catch (_) {}
    try { await requestAction('exit_app', { force:true }); }
    catch (error) { note('无法退出：' + error.message); }
  }

  async function runBarrier(id, wholeBatch){
    await flushAll(wholeBatch ? null : id);
    const guard = await requestAction('flush_saves', { task: wholeBatch ? null : id });
    if (guard && guard.message) note(guard.message);
  }

  const previousApi = api;
  api = async function(action, data = {}){
    if (BARRIER.has(action)) {
      const id = data.task || current;
      const wholeBatch = action === 'open_batch' || action === 'import_task';
      for (;;) {
        try { await runBarrier(id, wholeBatch); break; }
        catch (error) {
          // 后端说「有未落盘内容」时，把待处理项直接摆到界面上，让用户当场能点。
          await refreshNotices(true).catch(() => {});
          const isConflict = typeof window.__r2vQualityHasConflict === 'function' && window.__r2vQualityHasConflict(id || current);
          if (action !== 'exit_app' && !isConflict) throw error;
          const choice = await askBarrier(error, action === 'exit_app');
          if (choice === 'retry') continue;
          if (choice === 'overwrite') { await window.__r2vQualityForceSave?.(id || current); continue; }
          if (choice === 'reload') { await window.__r2vQualityReloadDisk?.(id || current); continue; }
          if (choice === 'force') { await forceExit(); return; }
          throw error;
        }
      }
    }
    return previousApi(action, data);
  };

  // 切题也走同一屏障。原有 changeTask 只做内存切换，不等待质检稿落盘。
  const previousChangeTask = changeTask;
  changeTask = async function(id){
    if (id === current) return previousChangeTask(id);
    try {
      await flushAll(current);
      await requestAction('flush_saves', { task: current });
      await window.__r2vQualityFlush?.(current);
    } catch (error) {
      await refreshNotices(true).catch(() => {});
      if (typeof window.__r2vQualityHasConflict === 'function' && window.__r2vQualityHasConflict(current)) {
        const choice = await askBarrier(error, false);
        if (choice === 'overwrite') {
          try { await window.__r2vQualityForceSave?.(current); return changeTask(id); }
          catch (err) { note('覆盖失败：' + err.message); return; }
        }
        if (choice === 'reload') {
          try { await window.__r2vQualityReloadDisk?.(current); return previousChangeTask(id); }
          catch (err) { note('重载失败：' + err.message); return; }
        }
        if (choice === 'retry') return changeTask(id);
      }
      note('已阻止切题：' + error.message);
      return;
    }
    return previousChangeTask(id);
  };

  /* ---------------- 编辑检查点（崩溃/断电恢复） ---------------- */
  function checkpointFor(owner){
    if (!owner) return null;
    if (owner.project !== 't2v') {
      const region = document.getElementById('r2v-quality');
      const page = document.getElementById('quality-page');
      if (!region || region.hidden || !page || typeof R2VRichText !== 'object') return null;
      const body = R2VRichText.read(page);
      const opinion = document.getElementById('quality-opinion');
      return { kind:'quality', payload:{ text:body.text, runs:body.runs, opinion:opinion ? opinion.value : '' } };
    }
    if ((docMode === 'sections' || docMode === 'markc') &&
        typeof sectionValues === 'function' && typeof sectionRuns === 'function') {
      const alt = typeof isAlternate === 'function' ? !!isAlternate(owner) : false;
      return { kind:'sections', payload:{ sections:sectionValues(owner), runs:sectionRuns(owner), alternate:alt } };
    }
    if (docMode === 'draft' && editing) {
      return { kind:'draft', payload:{ text:owner.draft || '' } };
    }
    return null;
  }

  function scheduleCheckpoint(){
    if (!current) return;
    const id = current;
    clearTimeout(checkpointTimer);
    checkpointTimer = setTimeout(() => {
      if (id !== current) return;
      const owner = tasks.find(item => item.id === id);
      writeCheckpoint(id, checkpointFor(owner));
    }, 300);
  }

  // 编辑区输入统一记检查点；粘贴框、筛选框不进入这里。
  document.addEventListener('input', event => {
    if (!event.target.closest('#quality-page,#quality-opinion,#sections-doc,#review-doc,#home-doc')) return;
    scheduleCheckpoint();
  }, true);

  // 打点检查点必须先于正式保存落地：save_markers 成功会清检查点，检查点若
  // 晚到就会留下永远清不掉的「假未落盘」，把切题/导出/退出全挡住（v4.7.2）。
  const previousPersistMarks = typeof persistMarks === 'function' ? persistMarks : null;
  if (previousPersistMarks && typeof serialSave === 'function') {
    persistMarks = function(){
      const owner = typeof task === 'function' ? task() : null;
      if (!owner || !owner.id) return previousPersistMarks.apply(this, arguments);
      const id = owner.id;
      const marks = structuredClone(owner.marks || []);
      dirtyMarks.set(id, marks);
      const checkpoint = api('recovery_checkpoint', {
        task:id, kind:'markers', payload:{ markers: marks }
      }).catch(() => null);
      checkpointWriting = checkpoint;
      const saving = serialSave('marks:'+id, async () => {
        await checkpoint;
        await api('save_markers', { task:id,
          markers:marks.map(mark => { const { at, ...rest } = mark; return { ...rest, time:at }; }) });
        if (dirtyMarks.get(id) === marks) dirtyMarks.delete(id);
      });
      saving.catch(() => {});
      return saving;
    };
  }

  /* ---------------- 恢复提示与坏题提示 ---------------- */
  function noticeHost(){
    let host = document.getElementById('workspace-notices');
    if (host) return host;
    const bar = document.getElementById('project-bar');
    const grab = document.getElementById('grab');
    host = document.createElement('div');
    host.id = 'workspace-notices';
    host.className = 'workspace-notices';
    host.hidden = true;
    if (bar) bar.after(host);
    else if (grab) grab.after(host);
    else document.querySelector('.paste')?.append(host);
    return host;
  }

  function noticeRow(kind, text, actions = []){
    const row = document.createElement('div');
    row.className = 'notice-row ' + kind;
    const label = document.createElement('span');
    label.className = 'notice-text';
    label.textContent = text;
    row.append(label);
    for (const [name, handler] of actions) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn';
      button.textContent = name;
      button.onclick = handler;
      row.append(button);
    }
    return row;
  }

  async function recoverItem(item){
    const label = taskLabel(item.task_key);
    if (!confirm('恢复 ' + label + ' 的' + kindName(item.kind) +
        '会覆盖当前未保存内容，继续？')) return;
    try {
      const restored = await requestAction('recovery_restore', { task:item.task_key, kind:item.kind });
      let data;
      try { data = JSON.parse(restored.message); }
      catch (_) { throw Error('恢复内容格式无效'); }
      const payload = data?.payload;
      if (!payload || typeof payload !== 'object') throw Error('恢复内容为空');
      const taskId = item.task_key;
      if (item.kind === 'quality') {
        await window.__r2vQualityFlush?.(taskId);
        await requestAction('save_quality_document', { task:taskId, document:payload, restore:true });
        window.__r2vAcceptRestore?.(taskId,payload);
      } else if (item.kind === 'sections') {
        await requestAction('save_sections', {
          task:taskId, sections:payload.sections, runs:payload.runs, alternate:!!payload.alternate
        });
      } else if (item.kind === 'draft') {
        await requestAction('save_draft', { task:taskId, text:String(payload.text || '') });
      } else if (item.kind === 'markers') {
        await requestAction('save_markers', { task:taskId, markers:payload.markers || [] });
      } else {
        throw Error('未知恢复类型：' + item.kind);
      }
      note('已恢复 ' + label + ' 的' + kindName(item.kind) + '并保存' +
        (data.backup ? '；恢复前的版本已另存为 ' + data.backup : ''));
      await reload();
    } catch (error) {
      note('恢复失败：' + error.message);
    }
  }

  function kindName(kind){
    return ({quality:'质检稿',sections:'六栏核对稿',draft:'草稿',markers:'时间点'})[kind] || kind;
  }

  let forceAllNotices = false;

  /* 屏障拦截后立刻拉一次待处理项，并把「恢复/忽略」直接摆出来，
     避免后端提示「还有未落盘内容」但界面里找不到可点的行。 */
  async function refreshNotices(force){
    if (force) forceAllNotices = true;
    try {
      const list = JSON.parse((await requestAction('recovery_pending', { task:current })).message);
      if (Array.isArray(list)) {
        snapshot.recovery_pending = list;
        if (!list.length) forceAllNotices = false;
      }
    } catch (_) { /* 取不到就沿用上一份快照 */ }
    updateNotices();
  }

  function updateNotices(){
    const host = noticeHost();
    const rows = [];
    const fatal = snapshot.quality_fatal;
    const issues = Array.isArray(snapshot.quality_issues) ? snapshot.quality_issues : [];
    if (fatal) {
      rows.push(noticeRow('error', '整份质检记录无法读取，原文件已保留，未做覆盖。请先备份批次目录：' + fatal));
    } else if (issues.length) {
      const names = issues.slice(0, 5).map(item => taskLabel(item.key || item.task_key) + '（' + (item.reason || '格式异常') + '）');
      const more = issues.length > 5 ? ' 等 ' + issues.length + ' 题' : '';
      rows.push(noticeRow('warn', '有 ' + issues.length + ' 题质检记录格式异常，已逐题隔离，健康题可继续：' + names.join('、') + more));
    }
    const rec = (Array.isArray(snapshot.recovery_pending) ? snapshot.recovery_pending : [])
      .filter(item => forceAllNotices || item.stale !== false);
    if (!rec.length) forceAllNotices = false;
    for (const item of rec) {
      const label = taskLabel(item.task_key);
      const when = item.saved_at ? '（' + item.saved_at + '）' : '';
      rows.push(noticeRow('recovery', '发现未落盘的' + kindName(item.kind) + '：' + label + when, [
        ['恢复', () => recoverItem(item)],
        ['忽略', async () => {
          try {
            await api('recovery_clear', { task:item.task_key, kind:item.kind });
            await reload();
          } catch (error) { note('无法忽略：' + error.message); }
        }]
      ]));
    }
    host.replaceChildren(...rows);
    host.hidden = rows.length === 0;
    applyVersion();
  }

  function applyVersion(){
    const version = document.documentElement.dataset.appVersion || '';
    if (!version) return;
    document.querySelectorAll('.client-version').forEach(node => { node.textContent = version; });
  }

  /* ---------------- 无表头项目模板 ---------------- */
  let templates = [];
  let currentTemplate = null;
  let manualPick = false;
  let detectTimer = null;
  let detectSequence = 0;

  function templateBar(){
    const grab = document.getElementById('grab');
    if (!grab || document.getElementById('project-bar')) return;
    const bar = document.createElement('div');
    bar.id = 'project-bar';
    bar.className = 'project-bar';
    bar.innerHTML = '<label class="project-pick">项目格式 ' +
      '<select id="project-select" aria-label="当前项目格式" title="选择已保存的项目格式"><option value="">自动识别</option></select></label>' +
      '<button type="button" id="mapping-check" class="btn">检查字段对应</button>' +
      '<button type="button" id="manage-formats" class="btn">管理格式</button>' +
      '<span id="project-note" role="status"></span>';
    // v4.7.5: 第一层必须独立横排，不能挤在编号按钮右边被压成竖字。
    (grab.closest('.pbody') || grab.parentElement).prepend(bar);
    bar.querySelector('#project-select').onchange = event => {
      clearTimeout(detectTimer);
      ++detectSequence;
      const id = event.target.value;
      manualPick = Boolean(id);
      currentTemplate = templates.find(t => t.id === id) || null;
      savePref({ templateId: currentTemplate ? currentTemplate.id : '' });
      document.getElementById('project-note').textContent = currentTemplate
        ? '将按「' + currentTemplate.name + '」导入，不再逐批确认'
        : '';
      if (!manualPick) detectTemplate();
    };
    bar.querySelector('#mapping-check').onclick = openMapping;
    bar.querySelector('#manage-formats').onclick = () => {
      const layer = document.createElement('div');
      layer.className = 'local-map-layer';
      const card = document.createElement('div');
      card.className = 'local-map-card';
      const close = document.createElement('button');
      close.textContent = '关闭格式管理';
      close.onclick = () => layer.remove();
      card.append(close);
      /* §12 模板分享：导出/导入格式包，换机或交接给同事用。 */
      const share = document.createElement('div');
      share.className = 'local-map-share';
      const exportBtn = document.createElement('button');
      exportBtn.textContent = '导出格式包';
      exportBtn.onclick = async () => {
        if (!templates.length) { note('当前没有可导出的格式'); return; }
        const name = prompt('导出哪些格式？留空 = 全部', templates.map(t => t.name).join('、'));
        if (name === null) return;
        const targets = templates.filter(t => !name.trim() || name.includes(t.name));
        if (!targets.length) { note('没有匹配的格式'); return; }
        const pack = {format: 'r2v-format-pack', version: 1, templates: []};
        for (const t of targets) {
          try {
            const one = JSON.parse(await api('template_export', {template_id: t.id}));
            pack.templates.push(one);
          } catch (e) { note('导出「' + t.name + '」失败：' + e.message); }
        }
        if (!pack.templates.length) return;
        const blob = new Blob([JSON.stringify(pack, null, 2)], {type: 'application/json'});
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url; link.download = 'r2v-format-pack-' + Date.now() + '.json';
        link.click(); URL.revokeObjectURL(url);
        note('已导出 ' + pack.templates.length + ' 个格式');
      };
      const importBtn = document.createElement('button');
      importBtn.textContent = '导入格式包';
      const importFile = document.createElement('input');
      importFile.type = 'file'; importFile.accept = '.json'; importFile.hidden = true;
      importBtn.onclick = () => importFile.click();
      importFile.onchange = async () => {
        const file = importFile.files?.[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = async (e) => {
          try {
            const payload = JSON.parse(e.target.result);
            const list = Array.isArray(payload) ? payload : (payload.templates || [payload]);
            let ok = 0;
            for (const one of list) {
              try {
                const record = JSON.parse(await api('template_import', {payload: one}));
                ok += 1;
                note('已导入格式「' + record.name + '」');
              } catch (err) { note('导入一个格式失败：' + err.message); }
            }
            if (ok) await refreshTemplates();
          } catch (err) { note('格式包解析失败：' + err.message); }
        };
        reader.readAsText(file);
        importFile.value = '';
      };
      share.append(exportBtn, importBtn, importFile);
      card.append(share);
      const list = document.createElement('div');
      list.className = 'local-map-rows';
      for (const template of templates) {
        const row = document.createElement('div');
        row.className = 'local-map-row';
        const name = document.createElement('span');
        name.textContent = template.name;
        const remove = document.createElement('button');
        remove.textContent = '删除格式';
        remove.onclick = async () => {
          if (!confirm('删除「' + template.name + '」字段设置？已抓取任务和文稿会保留。')) return;
          remove.disabled = true;
          try {
            await api('template_delete', {template_id:template.id});
            if (currentTemplate?.id === template.id) {
              currentTemplate = null;
              manualPick = false;
              document.getElementById('project-select').value = '';
              savePref({templateId:''});
            }
            await refreshTemplates();
            row.remove();
          } catch (error) { note(error.message); remove.disabled = false; }
        };
        const rename = document.createElement('button');
        rename.textContent = '改名';
        rename.onclick = async () => {
          const value = prompt('格式名称', template.name);
          if (!value?.trim()) return;
          try {
            await api('template_rename', {template_id:template.id, name:value.trim()});
            template.name = value.trim(); name.textContent = template.name;
            await refreshTemplates();
          } catch (error) { note(error.message); }
        };
        row.append(name, rename, remove); list.append(row);
      }
      card.append(list); layer.append(card); document.body.append(layer);
    };
  }

  async function refreshTemplates(){
    try {
      const result = await api('template_list');
      templates = JSON.parse(result.message || '[]');
    } catch (_) { templates = []; }
    const select = document.getElementById('project-select');
    if (!select) return;
    const keep = select.value;
    select.replaceChildren(new Option('自动识别', ''));
    for (const t of templates) select.append(new Option(t.name + ' · ' + t.project.toUpperCase(), t.id));
    const remembered = keep || prefs.templateId;
    select.value = remembered && templates.some(t => t.id === remembered) ? remembered : '';
    currentTemplate = templates.find(t => t.id === select.value) || null;
    manualPick = !!select.value;
    if (currentTemplate) setProjectNote('将按「' + currentTemplate.name + '」导入，不再逐批确认');
    if (!manualPick) detectTemplate();
  }

  function setProjectNote(text){
    const node = document.getElementById('project-note');
    if (node) node.textContent = text || '';
  }

  async function detectTemplate(){
    clearTimeout(detectTimer);
    if (manualPick) return;
    const paste = document.getElementById('paste');
    const text = paste ? paste.value : '';
    if (!text.trim()) {
      currentTemplate = null;
      const select = document.getElementById('project-select');
      if (select) select.value = '';
      setProjectNote('');
      return;
    }
    const seq = ++detectSequence;
    detectTimer = setTimeout(async () => {
      if (seq !== detectSequence || manualPick) return;
      try {
        const preview = JSON.parse((await api('column_preview', { text })).message);
        if (seq !== detectSequence || manualPick) return;
        const match = preview.match;
        const select = document.getElementById('project-select');
        currentTemplate = match || null;
        if (select) select.value = match ? match.id : '';
        setProjectNote(match
          ? '已自动匹配「' + match.name + '」；点「立即抓取」按已确认字段导入'
          : (preview.reason || '没有匹配的已保存模板，请先检查字段对应'));
      } catch (error) {
        currentTemplate = null;
        setProjectNote('自动识别失败：' + error.message);
      }
    }, 350);
  }

  /* 字段对应：显示真实内容卡片，优先用已保存模板映射，用户只管确认。 */
  async function openMapping(){
    const paste = document.getElementById('paste');
    const text = paste ? paste.value : '';
    if (!text.trim()) return note('先粘贴任务数据行，再检查字段对应');
    let preview;
    try { preview = JSON.parse((await api('column_preview', { text })).message); }
    catch (error) { return note('无法读取列内容：' + error.message); }
    const cols = preview.columns || [];
    if (!cols.length) return note('没有读到可用列');
    const matched = preview.match;
    const seed = matched?.mapping || guessMapping(cols);
    const options = (multi, selected) => {
      const chosen = new Set((multi ? (Array.isArray(selected) ? selected : []) : [selected])
        .filter(value => Number.isInteger(value)).map(String));
      return cols.map(c => '<option value="' + c.index + '"' +
        (chosen.has(String(c.index)) ? ' selected' : '') + '>' +
        c.label + '（' + c.filled + ' 填写 / ' + c.links + ' 链接）</option>').join('');
    };
    const field = (key, label, multi) => '<label>' + label + (multi ? '（可多选）' : '') +
      '<select data-field="' + key + '"' + (multi ? ' multiple size="3"' : '') + '>' +
      '<option value="">不使用</option>' + options(multi, seed[key]) + '</select></label>';
    const project = matched?.project || 'r2v';
    const body = '<h2>检查字段对应</h2>' +
      '<p class="identity-hint">以下是粘贴内容的真实列。保存后同一项目格式不再逐批确认；列结构一变会重新要求确认。</p>' +
      '<div class="mapping-preview">' + cols.map(c =>
        '<div class="mapping-col"><b>' + c.label + '</b><span>' + c.filled + '/' + c.rows +
        ' 填写 · ' + c.links + ' 链接' + (c.has_count ? ' · 素材数量' : '') + '</span>' +
        '<em>' + esc(c.head || '（空）') + '</em></div>').join('') + '</div>' +
      '<div class="mapping-fields">' +
      field('sample_id', '样本 ID') + field('target', '目标视频') +
      field('image', '参考图片', true) + field('audio', '参考音频', true) +
      field('video', '参考视频', true) +
      field('annotation', '一稿（原稿/机标）') + field('caption', '二稿（成稿/修订）') +
      field('instruction', '原始指令') + field('count', '素材数量（可选）') +
      '</div>' +
      '<label>项目格式<select id="map-project">' +
      '<option value="r2v"' + (project === 'r2v' ? ' selected' : '') + '>R2V</option>' +
      '<option value="t2v"' + (project === 't2v' ? ' selected' : '') + '>T2V</option></select></label>' +
      '<label>项目/模板名称<input id="map-name" maxlength="60" value="' +
      esc(matched ? matched.name : '') + '"></label>' +
      '<p class="identity-hint" id="map-match">' + esc(preview.reason || '') + '</p>' +
      '<div class="error-line" id="map-error" role="alert"></div>' +
      '<div class="buttons"><button class="btn" id="map-cancel">取消</button>' +
      '<button class="btn yellow" id="map-save">保存并使用</button></div>';
    showDialog(body, () => {
      document.getElementById('map-cancel').onclick = hideDialog;
      document.getElementById('map-save').onclick = async () => {
        const error = document.getElementById('map-error');
        const mapping = {};
        for (const select of document.querySelectorAll('[data-field]')) {
          if (select.multiple) {
            const values = [...select.selectedOptions]
              .map(option => option.value)
              .filter(value => value !== '')
              .map(Number)
              .filter(value => Number.isInteger(value));
            if (values.length) mapping[select.dataset.field] = values;
          } else if (select.value !== '') {
            mapping[select.dataset.field] = Number(select.value);
          }
        }
        const button = document.getElementById('map-save');
        button.disabled = true; error.textContent = '';
        try {
          const record = JSON.parse((await api('template_save', {
            name:document.getElementById('map-name').value,
            project:document.getElementById('map-project').value,
            mapping, text,
            template_id:matched?.id || undefined,
          })).message);
          hideDialog();
          await refreshTemplates();
          const select = document.getElementById('project-select');
          manualPick = true;
          if (select) { select.value = record.id; }
          currentTemplate = record;
          savePref({ templateId: record.id });
          setProjectNote('将按「' + record.name + '」导入，不再逐批确认');
          note('已保存项目格式「' + record.name + '」，可直接点「立即抓取」');
        } catch (failure) {
          error.textContent = failure.message;
        } finally { button.disabled = false; }
      };
    });
  }

  /* v4.7.5：按整列多数票猜角色，不再由第一个非空单元格替整列拍板。
     参考列整批为空是合法缺省，不参与投票，也不会让后续列前移。 */
  function guessMapping(cols){
    const out = {};
    if (cols[0]) out.sample_id = 0;
    const votes = (col, re) => (col.samples && col.samples.length ? col.samples : [col.head])
      .filter(v => re.test(v || '')).length;
    const ranked = re => cols.filter(c => votes(c, re) > 0)
      .sort((a,b) => votes(b,re) - votes(a,re) || b.links - a.links);
    const VIDEO = /\.(mp4|mov|mkv|webm|m4v)(\?|#|$)/i;
    const IMAGE = /\.(jpe?g|png|webp|gif|bmp|heic)(\?|#|$)/i;
    const AUDIO = /\.(mp3|wav|m4a|aac|flac|ogg|opus)(\?|#|$)/i;
    const target = ranked(VIDEO)[0];
    if (target) out.target = target.index;
    const images = ranked(IMAGE).filter(c => c.index !== out.target);
    const audios = ranked(AUDIO).filter(c => c.index !== out.target && !images.some(i => i.index === c.index));
    const videos = ranked(VIDEO).filter(c => c.index !== out.target &&
      !images.some(i => i.index === c.index) && !audios.some(a => a.index === c.index));
    if (images.length) out.image = images.map(c => c.index);
    if (audios.length) out.audio = audios.map(c => c.index);
    if (videos.length) out.video = videos.map(c => c.index);
    const counters = cols.filter(c => c.has_count);
    if (counters.length) out.count = counters[0].index;
    const longs = cols.filter(c => c.long);
    if (longs.length) {
      out.annotation = longs[0].index;
      if (longs.length > 1) out.caption = longs[1].index;
    }
    return out;
  }

  /* 统一提交解析：不再在按钮 click 阶段劫持，由 review.html 的 submit() 统一调用，
     保证点按钮、⌘/Ctrl+Enter、自动抓取走完全一致的路由；列数变化时自动解除旧模板锁定。 */
  function estimateColumns(text) {
    const line = String(text || '').replace(/\r\n?/g, '\n').split('\n').find(l => l.trim()) || '';
    return line ? line.split('\t').length : 0;
  }

  function resolveForSubmit(text) {
    if (!currentTemplate) return null;
    const expectedCols = currentTemplate.signature?.columns;
    const actualCols = estimateColumns(text);
    const detectedProject = window.R2VProject?.detect?.(text) || '';
    // 手动选中的模板若列数或项目类型明显不符，自动退回智能识别，避免切换表格时死锁报错。
    if (manualPick) {
      if ((expectedCols && actualCols && actualCols !== expectedCols && actualCols >= 4) ||
          (detectedProject && currentTemplate.project && detectedProject !== currentTemplate.project)) {
        const oldName = currentTemplate.name || '已选模板';
        currentTemplate = null;
        manualPick = false;
        const select = document.getElementById('project-select');
        if (select) select.value = '';
        savePref({ templateId: '' });
        setProjectNote('内容结构已变化，已自动从「' + oldName + '」切回自动识别');
        return null;
      }
      return currentTemplate;
    }
    // 自动识别模式下：若核心自动路由已明确识别出 T2V 或 R2V（含表头或完整特征），
    // 优先走统一智能引擎（支持 boss/Caption V2/长 ID/纯哈希），不再被旧模板误拦。
    if (detectedProject) return null;
    return currentTemplate;
  }

  function installTemplateSubmit(){
    /* 已统一收口至 review.html submit() -> __workspaceTemplates.resolveForSubmit() */
  }

  window.__workspaceTemplates = { refreshTemplates, openMapping, resolveForSubmit, current:() => currentTemplate };

  /* ---------------- 初始化 ---------------- */
  loadPrefs().then(() => {
    sideOn = prefs.opinionSide === true;
    installToggle();
    applySide();
  });
  templateBar();
  installTemplateSubmit();
  refreshTemplates();
  noticeHost();

  // 粘贴数据变化时只做模板匹配，不提交；是否下载仍由用户或原自动开关决定。
  document.getElementById('paste')?.addEventListener('input', () => {
    clearTimeout(detectTimer);
    detectTimer = setTimeout(detectTemplate, 250);
  });

  // 侧栏显隐统一由 applySide 控制，编辑过程中避免短暂隐藏导致失焦。
  const previousRenderDocs = renderDocs;
  renderDocs = function(){
    const result = previousRenderDocs.apply(this, arguments);
    installToggle();
    applySide();
    return result;
  };

  // 每次状态刷新后更新恢复、坏题和版本提示。
  const previousReload = reload;
  reload = async function(){
    const result = await previousReload.apply(this, arguments);
    updateNotices();
    return result;
  };
  updateNotices();

  addEventListener('resize', () => applySide());
  document.addEventListener('pearcy-page-change', () => applySide());

  // 供外部（诊断/测试）查询侧栏、保存屏障和模板状态
  window.__workspacePolish = {
    applySide, flushAll, updateNotices,
    prefs:() => ({ ...prefs }),
    template:() => currentTemplate,
  };
})();
