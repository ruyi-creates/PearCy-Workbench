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
  tip.style.cssText = 'position:fixed;z-index:10010;pointer-events:none;background:linear-gradient(#fff,#f5f7fa);color:#263447;padding:10px 14px;border:1px solid #cbd5e2;box-shadow:inset 0 1px #fff,0 6px 22px #26344728;border-radius:9px;font-size:13px;max-width:min(340px,35vw);line-height:1.7;white-space:pre-line';
  tip.hidden = true;
  document.body.append(tip);
  let enabled = localStorage.getItem('pearcy.subject-colors') !== 'off';
  let focusId = null, locked = null, timer = null, frame = null, composing = false, hoverDelay = null, hideDelay = null, tipAnchor = null;
  let lastKey = '', entries = [], wordEntries = [], definitions = new Map();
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
    for (const area of areas()) {
      const flat = window.R2VRichText?.flatten(area);
      if (!flat) continue;
      // Quoted speech and screen literals cannot introduce manuscript entities.
      const protectedSpans = [...flat.text.matchAll(/\{[^{}]*(?:\}|$)|【[^【】]*(?:】|$)/g)]
        .map(m => [m.index, m.index + m[0].length]);
      // Keep this list conservative. Repeated Chinese characters can be valid
      // sound words or actions (沙沙、碰碰、渐渐), so never underline them generically.
      const wordPattern = /缓缓|微微|慢慢|近景景|中景景|远景景|全景景|特写写|镜头镜头|画面画面|主体主体|随后随后|的的|地地|了了|着着|虚虚化/g;
      for (const match of flat.text.matchAll(wordPattern)) {
        if (protectedSpans.some(([a,b]) => match.index >= a && match.index < b)) continue;
        wordEntries.push({area, flat, word: match[0], message:/^(缓缓|微微|慢慢)$/.test(match[0])?'项目禁用词：'+match[0]+'。按实际动作改写或删除。':'重复用词：'+match[0]+'。核对并删除多余部分。', start: match.index, end: match.index + match[0].length});
      }
      const addIssue = (start,end,message) => wordEntries.push({area,flat,word:flat.text.slice(start,end),start,end,message});
      const allowed = [...flat.text.matchAll(/【[^】]*】|《[^》]*》|\{[^}]*\}/g)].map(m=>[m.index,m.index+m[0].length]);
      for (const m of flat.text.matchAll(/[ \t　]+/g)) {
        if (allowed.some(([a,b])=>m.index>=a&&m.index<b)) continue;
        const lineStart=flat.text.lastIndexOf('\n',m.index-1)+1;
        if (m[0]===' ' && flat.text.slice(lineStart,m.index)==='##') continue;
        addIssue(m.index,m.index+m[0].length,'多余空格，仅标题 ## 后保留一个空格');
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
          definitions.set(id, flat.text.slice(m.index + m[0].length + 1).split('\n')[0].slice(0, 160));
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
    tip.hidden = true;
    layer.replaceChildren();
    clearTimeout(timer);
    if (reviewVisible()) schedule();
  });
  function paint() {
    frame = null;
    layer.replaceChildren();
    if (!reviewVisible()) return;
    const fragment = document.createDocumentFragment();
    for (const entry of [...(enabled ? entries : []), ...wordEntries]) {
      if (!entry.area.isConnected || !entry.area.getClientRects().length) continue;
      const active = entry.id === (locked || focusId);
      // Keep other subjects visible while one identity is locked.
      
      const range = rangeAt(entry.flat, entry.start, entry.end);
      if (!range) continue;
      const clip = entry.area.getBoundingClientRect();
      for (const rect of range.getClientRects()) {
        const left = Math.max(rect.left,clip.left,0), right = Math.min(rect.right,clip.right,innerWidth);
        const top = Math.max(rect.top,clip.top,0), bottom = Math.min(rect.bottom,clip.bottom,innerHeight);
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
  function schedule() { clearTimeout(timer); timer = setTimeout(refresh,180); }
  function repaint() { if (!frame) frame = requestAnimationFrame(paint); }
  function clearFocus() {
    clearTimeout(hoverDelay);
    clearTimeout(hideDelay);
    hideDelay = setTimeout(() => {
      focusId = locked; tip.hidden = true; repaint();
    }, 200);
  }
  function hover(event) {
    if (!reviewVisible()) return;
    clearTimeout(hideDelay);
    const area = event.target.closest?.(selector);
    if (!area) { clearFocus(); return; }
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
    const editor = hit.area.getBoundingClientRect();
    tip.style.left = Math.max(12,Math.min(editor.left + 12,innerWidth - 360))+'px';
    tip.style.top = Math.max(12,Math.min(editor.top + 12,innerHeight - 180))+'px';
    tip.hidden = false;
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
      if (event.key === 'Escape') locked = null;
      focusId = locked; tip.hidden = true; repaint(); updateTracking();
    }
  });
  document.addEventListener('input',event => { if (event.target.closest?.(selector)) schedule(); },true);
  document.addEventListener('compositionstart',() => { composing = true; repaint(); },true);
  document.addEventListener('compositionend',() => { composing = false; schedule(); },true);
  document.addEventListener('selectionchange',repaint);
  document.addEventListener('scroll',() => { clearTimeout(hoverDelay); clearTimeout(hideDelay); tipAnchor=null; tip.hidden = true; repaint(); },true);
  window.addEventListener('resize',repaint);
  new MutationObserver(records => {
    if (records.some(r => (r.type === 'attributes' && r.target.closest('#review') && r.target.querySelector(selector)) || (r.target.nodeType === 1 ? r.target : r.target.parentElement)?.closest?.(selector) || [...r.addedNodes,...r.removedNodes].some(n => n.nodeType === 1 && (n.matches?.(selector) || n.querySelector?.(selector))))) schedule();
  }).observe(document.body,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['hidden']});
  refresh();
})();
