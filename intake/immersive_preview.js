/* R2V 统一媒体预览器：参考图片、参考视频、目标视频共用一套内容级缩放。
   视频沿用页面里的真实节点（保留播放进度与监听器）；图片在预览时才创建大图层。
   适配/填充/放大/缩小/重置/拖动/双击只作用于内容层，不缩放顶栏与底栏。

   布局约定（复核意见 §1 / §2）：
   - 只有一套顶栏、一套底栏，纵向三行 grid，画布夹在中间，天然不重叠。
   - 顶栏：返回并排核对 | 标题（参考素材 3 / 8 或 目标视频）| 关闭。
   - 底栏：上一项 | 下一项 | 适应 填充 放大 缩小 重置 全屏 | 收起；视频时下方再加进度条。
   - 上一项/下一项只切当前任务内的参考素材，不切任务；首末项禁用，不循环。
   - 收起后底栏只留细进度条与展开入口；鼠标静止自动隐藏，焦点在控制区时不隐藏。 */
(function (root) {
 'use strict';
 const doc = root.document;
 if (!doc) return;
 const CLASS = 'immersive-preview';
 const FOCUS = 'focus-media';
 const CONTROLS = 'immersive-controls';
 const VIEWER_ID = 'r2v-media-viewer';
 const HIDE_DELAY = 1800;
 let hideTimer = null, pointerRaf = null, resizeRaf = null, lastPointer = 0;
 let current = null, mode = 'fit', scale = 1, tx = 0, ty = 0, drag = null, cachedCanvasRect = null;
 let collapsed = false, progressVideo = null, resumeAfterSeek = false;
 let progressHandler = null, rangeSeeking = false;

 function isOn() { return !!(current && doc.body.classList.contains(CLASS)); }

 function make(tag, cls, text) {
  const node = doc.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
 }

 function button(cls, label, title) {
  const node = make('button', cls, label);
  node.type = 'button';
  if (title) node.title = title;
  return node;
 }

 /* 导航数据由页面提供：只有页面知道当前任务的素材列表与当前参考索引。 */
 function nav() {
  const api = root.R2VMediaNav;
  return api && typeof api.list === 'function' ? api : null;
 }

 function navItems() {
  const api = nav();
  if (!api) return [];
  try {
   const items = api.list();
   return Array.isArray(items) ? items : [];
  } catch (_) { return []; }
 }

 function navPosition() {
  const api = nav();
  if (!api || current?.kind !== 'reference') return -1;
  const items = navItems();
  const index = typeof api.current === 'function' ? api.current() : -1;
  return items.findIndex(item => item && item.index === index);
 }

 function overlay() {
  let view = doc.getElementById(VIEWER_ID);
  if (view) return view;
  view = make('div', 'r2v-media-viewer');
  view.id = VIEWER_ID;
  view.hidden = true;

  const topbar = make('div', 'r2v-media-topbar');
  const back = button('r2v-media-back', '返回并排核对', '退出放大，回到并排核对（Esc）');
  const title = make('span', 'r2v-media-title', '');
  title.setAttribute('aria-live', 'polite');
  const close = button('r2v-media-close', '关闭', '退出放大预览（Esc）');
  close.addEventListener('click', event=>{event.stopPropagation();closePreview();});
  topbar.append(back, title, close);

  const canvas = make('div', 'r2v-media-canvas');
  const content = make('div', 'r2v-media-content');
  canvas.append(content);

  const bottom = make('div', 'r2v-media-bottom');
  const row = make('div', 'r2v-media-row');
  const prev = button('r2v-media-btn r2v-media-nav', '‹ 上一项', '上一份参考素材');
  const next = button('r2v-media-btn r2v-media-nav', '下一项 ›', '下一份参考素材');
  const sep = make('span', 'r2v-media-sep');
  const tools = [
   ['适应', () => { setMode('fit'); resetZoom(); }, '恢复适应窗口并复位缩放'],
   ['填充', () => setMode('fill'), '铺满窗口（可能裁切）'],
   ['放大', () => zoom(1.25), '放大内容'],
   ['缩小', () => zoom(0.8), '缩小内容'],
   ['全屏', toggleFullscreen, '切换系统全屏'],
  ];
  const toolNodes = tools.map(([label, fn, hint]) => {
   const node = button('r2v-media-btn r2v-media-tool', label, hint);
   node.addEventListener('click', event => { event.stopPropagation(); fn(); });
   return node;
  });
  const spacer = make('span', 'r2v-media-spacer');
  const fold = button('r2v-media-btn r2v-media-fold', '收起', '隐藏工具按钮，只留进度条');
  const layout=button('r2v-media-btn r2v-media-layout','透明悬浮','切换为透明悬浮控制条');
  view.dataset.controlsMode='docked';layout.setAttribute('aria-pressed','false');
  layout.addEventListener('click',event=>{
   event.stopPropagation();const floating=view.dataset.controlsMode!=='floating';
   view.dataset.controlsMode=floating?'floating':'docked';layout.textContent=floating?'固定下方':'透明悬浮';
   layout.setAttribute('aria-pressed',String(floating));showControls();
  });
  row.append(prev, next, sep, ...toolNodes, spacer, layout, fold);

  const progress = make('div', 'r2v-media-progress');
  const play = button('r2v-media-play', '播放', '播放或暂停当前预览视频');
  play.addEventListener('click', event => {event.stopPropagation(); togglePreviewPlayback();});
  const now = make('span', 'r2v-media-time', '0.000');
  const range = doc.createElement('input');
  range.type = 'range';
  range.className = 'r2v-media-range';
  range.min = '0';
  range.max = '0';
  range.step = '0.001';
  range.value = '0';
  range.setAttribute('aria-label', '预览进度');
  const total = make('span', 'r2v-media-time', '0.000');
  const speedWrap = make('div', 'r2v-media-speeds');
  speedWrap.setAttribute('role', 'group');
  speedWrap.setAttribute('aria-label', '预览倍速');
  const speedButtons = [0.5, 1, 1.5, 2].map(rate => {
   const b = button('r2v-media-speed', rate + '×', '切换播放倍速为 ' + rate + '×');
   b.dataset.rate = String(rate);
   b.addEventListener('click', event => {
    event.stopPropagation();
    const video = progressVideo;
    if (video) video.playbackRate = rate;
    if (current?.kind === 'target' && typeof root.r2vSetPlaybackRate === 'function') {
     root.r2vSetPlaybackRate(rate);
    }
    syncSpeedButtons(view, rate);
    showControls();
   });
   speedWrap.append(b);
   return b;
  });
  progress.append(play, now, range, total, speedWrap);
  view._play = play;
  view._speedButtons = speedButtons;
  progress.hidden = true;

  bottom.append(row, progress);
  view.append(topbar, canvas, bottom);
  (doc.body || doc.documentElement).append(view);
  view._canvas = canvas;
  view._content = content;
  view._topbar = topbar;
  view._title = title;
  view._back = back;
  view._prev = prev;
  view._next = next;
  view._fold = fold;
  view._row = row;
  view._tools = toolNodes;
  view._progress = progress;
  view._range = range;
  view._now = now;
  view._total = total;

  back.addEventListener('click', event => { event.stopPropagation(); closePreview(); });
  prev.addEventListener('click', event => { event.stopPropagation(); navigate(-1); });
  next.addEventListener('click', event => { event.stopPropagation(); navigate(1); });
  fold.addEventListener('click', event => { event.stopPropagation(); setCollapsed(!collapsed); });
  let rangeScrubTimer = 0;
  let rangeLastSeekTs = 0;
  const RANGE_SCRUB_MS = 33;
  let session = 0, lastValue = 0, listen = 0;
  const applyRangeValue = (video, value) => {
   if (!video || video !== progressVideo || !Number.isFinite(value)) return;
   if (rangeSeeking && video.seeking) {
    const owner = session;
    if (!rangeScrubTimer) rangeScrubTimer = setTimeout(() => {
     rangeScrubTimer = 0;
     if (owner === session && rangeSeeking) applyRangeValue(video, Number(range.value));
    }, 16);
    return;
   }
   const dur = Number.isFinite(video.duration) ? video.duration : value;
   video.currentTime = Math.max(0, Math.min(value, dur));
  };
  range.addEventListener('pointerdown', () => {
   const video = progressVideo;
   session++;
   clearTimeout(listen);
   lastValue = Number(range.value);
   rangeLastSeekTs = -Infinity;
   clearTimeout(rangeScrubTimer);
   rangeScrubTimer = 0;
   rangeSeeking = true;
   resumeAfterSeek = !!video && !video.paused && !video.ended;
   if (video && video.paused) video.play?.().catch?.(() => {});
  });
  range.addEventListener('input', () => {
   const video = progressVideo;
   if (!video) return;
   const value = Number(range.value);
   if (rangeSeeking && value !== lastValue) {
    if (value < lastValue && !video.paused) video.pause();
    clearTimeout(listen);
    if (video.paused) listen = setTimeout(()=>{
     if (rangeSeeking && progressVideo === video) video.play()?.catch?.(()=>{});
    },160);
    lastValue = value;
   }
   if (Number.isFinite(value)) now.textContent = value.toFixed(3);
   const ts = (root.performance?.now?.() ?? Date.now());
   const elapsed = ts - rangeLastSeekTs;
   if (!rangeSeeking || (elapsed >= RANGE_SCRUB_MS && !video.seeking)) {
    rangeLastSeekTs = ts;
    clearTimeout(rangeScrubTimer);
    rangeScrubTimer = 0;
    applyRangeValue(video, value);
   } else if (!rangeScrubTimer) {
    rangeScrubTimer = setTimeout(() => {
     rangeScrubTimer = 0;
     rangeLastSeekTs = (root.performance?.now?.() ?? Date.now());
     if (rangeSeeking) applyRangeValue(video, Number(range.value));
    }, Math.max(8, RANGE_SCRUB_MS - elapsed));
   }
  });
  const finishSeek = () => {
   if (!rangeSeeking) return;
   rangeSeeking = false;
   clearTimeout(rangeScrubTimer);
   rangeScrubTimer = 0;
   const video = progressVideo;
   clearTimeout(listen);
   const completed = session;
   const shouldResume = resumeAfterSeek;
   resumeAfterSeek = false;
   const value = Number(range.value);
   if (video && Number.isFinite(value)) {
    video.pause?.();
    const dur = Number.isFinite(video.duration) ? video.duration : value;
    const targetAt = Math.max(0, Math.min(value, dur));
    if (shouldResume) {
     let resumed = false;
     const onSettled = () => {
      if (resumed) return;
      resumed = true;
      clearTimeout(fallback);
      if (completed === session && video === progressVideo) video.play?.().catch?.(() => {});
     };
     const fallback = setTimeout(onSettled, 120);
     video.addEventListener?.('seeked', onSettled, {once: true});
    }
    video.currentTime = targetAt;
   }
  };
  range.addEventListener('pointerup', finishSeek);
  range.addEventListener('pointercancel', finishSeek);
  range.addEventListener('change', finishSeek);
  return view;
 }

 async function togglePreviewPlayback() {
  const video=current?.element;if(!video||video.tagName!=='VIDEO')return;
  try {if(video.paused)await video.play();else video.pause();}
  catch(error){root.note?.('播放未成功：'+error.message);}
  syncProgress();showControls();
 }
 function applyTransform() {
  const view = overlay();
  view._content.style.transform = 'translate(' + tx + 'px,' + ty + 'px) scale(' + scale + ')';
 }

 function setMode(next) {
  mode = next === 'fill' ? 'fill' : 'fit';
  if (current && current.element) current.element.style.objectFit = mode === 'fill' ? 'cover' : 'contain';
  const view = overlay();
  view.dataset.fit = mode;
  scale = 1; tx = 0; ty = 0;
  applyTransform();
  showControls();
 }

 function getCanvasRect() {
  cachedCanvasRect = overlay()._canvas.getBoundingClientRect();
  return cachedCanvasRect;
 }
 function zoom(factor, clientX, clientY) {
  const rect=getCanvasRect();
  const x=Number.isFinite(clientX)?clientX-rect.left-rect.width/2:0;
  const y=Number.isFinite(clientY)?clientY-rect.top-rect.height/2:0;
  const next=Math.max(0.25,Math.min(8,scale*factor)),ratio=next/scale;
  tx=x-(x-tx)*ratio;ty=y-(y-ty)*ratio;scale=next;
  applyTransform();throttledControls();
 }

 /* 适应=重置：切回适应窗口同时复位缩放和拖动，不再保留独立的"重置"按钮。 */
 function resetZoom() { scale = 1; tx = 0; ty = 0; applyTransform(); }
 function reset() { setMode('fit'); resetZoom(); }

 /* 收起态：底栏只留细进度条与展开入口，工具按钮不占画面。 */
 function setCollapsed(next) {
  collapsed = !!next;
  const view = overlay();
  view.dataset.collapsed = collapsed ? '1' : '0';
  view._fold.textContent = collapsed ? '展开' : '收起';
  view._fold.title = collapsed ? '显示适应/填充等工具按钮' : '隐藏工具按钮，只留进度条';
  if (!collapsed) showControls(); else showControls();
 }

 function controlsFocused() {
  const view = doc.getElementById(VIEWER_ID);
  const active = doc.activeElement;
  if (!view || !active || active === doc.body) return false;
  if (!view.contains(active)) return false;
  return /^(BUTTON|INPUT|SELECT|TEXTAREA)$/.test(active.tagName || '');
 }

 function hideControls() {
  doc.body.classList.remove(CONTROLS);
  if (hideTimer !== null) { root.clearTimeout(hideTimer); hideTimer = null; }
 }

 function showControls() {
  if (!isOn()) return;
  doc.body.classList.add(CONTROLS);
  if (hideTimer !== null) root.clearTimeout(hideTimer);
  hideTimer = root.setTimeout(() => {
   hideTimer = null;
   // 键盘焦点仍在控制区时不允许自动隐藏，否则键盘操作会失去定位。
   if (controlsFocused() || (current?.element?.tagName==='VIDEO' && current.element.paused)) { showControls(); return; }
   doc.body.classList.remove(CONTROLS);
  }, HIDE_DELAY);
 }

 function throttledControls() {
  const now = root.performance?.now ? root.performance.now() : Date.now();
  if (now - lastPointer < 90) return;
  lastPointer = now;
  if (pointerRaf) return;
  pointerRaf = (root.requestAnimationFrame || (fn => fn()))(() => {
   pointerRaf = null;
   showControls();
  });
 }

 /* 进度条只跟随真实 video.currentTime，不做本地插值，避免显示值与实际不符。
    用媒体事件驱动而不是 requestAnimationFrame 递归：递归在同步替身下会栈溢出，
    而且在视频暂停时白白占用一帧一帧的回调。 */
 const PROGRESS_EVENTS = ['timeupdate', 'durationchange', 'loadedmetadata', 'seeked', 'play', 'pause'];

 function syncSpeedButtons(view, rate) {
  if (!view?._speedButtons) return;
  const live = Number.isFinite(rate) && rate > 0 ? rate : 1;
  for (const b of view._speedButtons) {
   const active = Math.abs(Number(b.dataset.rate) - live) < 0.001;
   if (active) b.classList.add('on'); else b.classList.remove('on');
   b.setAttribute('aria-pressed', String(active));
  }
 }
 function syncProgress() {
  const video = progressVideo;
  if (!video) return;
  const view = overlay();
  const duration = Number.isFinite(video.duration) ? video.duration : 0;
  const at = Number.isFinite(video.currentTime) ? video.currentTime : 0;
  view._range.max = String(duration || 0);
  if (!rangeSeeking) view._range.value = String(at);
  view._now.textContent = at.toFixed(3);
  view._total.textContent = duration.toFixed(3);
  view._play.textContent = video.paused ? '播放' : '暂停';
  syncSpeedButtons(view, video.playbackRate || 1);
 }

 function stopProgress() {
  if (progressVideo && progressHandler && typeof progressVideo.removeEventListener === 'function') {
   for (const name of PROGRESS_EVENTS) {
    progressVideo.removeEventListener(name, progressHandler);
   }
  }
  progressVideo = null;
  progressHandler = null;
  resumeAfterSeek = false;
  rangeSeeking = false;
 }

 function startProgress(video) {
  stopProgress();
  const view = overlay();
  if (!video || video.tagName !== 'VIDEO') {
   view._progress.hidden = true;
   return;
  }
  progressVideo = video;
  progressHandler = syncProgress;
  if (typeof video.addEventListener === 'function') {
   for (const name of PROGRESS_EVENTS) video.addEventListener(name, progressHandler);
  }
  view._progress.hidden = false;
  syncProgress();
 }

 function updateTitle() {
  const view = overlay();
  const reference = current?.kind === 'reference';
  view._back.hidden = !reference;
  view._title.textContent = current?.title || (reference ? '参考素材' : '目标视频');
  const items = reference ? navItems() : [];
  const pos = navPosition();
  view._prev.hidden = !reference;
  view._next.hidden = !reference;
  if (!reference) return;
  view._prev.disabled = pos <= 0;
  view._next.disabled = pos < 0 || pos >= items.length - 1;
  if (pos >= 0) view._title.textContent = '参考素材 ' + (pos + 1) + ' / ' + items.length;
 }

 /* 换素材或退出预览：归还节点并复位缩放；退出预览时保留视频原播放状态不断流。 */
 function detach(options) {
  const view = doc.getElementById(VIEWER_ID);
  const pauseVideo = !!options?.pauseVideo;
  stopProgress();
  cachedCanvasRect = null;
  if (!current) return null;
  const element = current.element;
  const wasPlaying = !pauseVideo && element && element.tagName === 'VIDEO' && !element.paused && !element.ended;
  if (pauseVideo && element && element.tagName === 'VIDEO') {
   try { element.pause(); } catch (_) {}
  }
  if (current.owned && current.original) {
   element.removeAttribute('src');
  } else if (current.parent && element.parentNode === view?._content) {
   current.parent.insertBefore(element, current.next);
   if (wasPlaying && element.paused) {
    try { element.play?.()?.catch?.(() => {}); } catch (_) {}
   }
  }
  if (element?.dataset) {
   delete element.dataset.r2vImmersiveRole;
   element.style.objectFit = '';
  }
  if (view?._content) {
   delete view._content.dataset.r2vRole;
   view._content.replaceChildren();
  }
  const owned = current.owned && current.original ? current.original : null;
  current = null;
  scale = 1; tx = 0; ty = 0; drag = null;
  applyTransform();
  return owned;
 }

 function navigate(delta) {
  const api = nav();
  if (!api || typeof api.activate !== 'function') return;
  const items = navItems();
  const pos = navPosition();
  if (pos < 0) return;
  const target = pos + delta;
  if (target < 0 || target >= items.length) return;   // 首末项不循环
  const wanted = items[target];
  // 先释放当前节点（暂停、归位），再让页面换素材，顺序反了会留下两个播放器。
  const returnState = current?.returnState;
  detach({pauseVideo: true});
  api.activate(wanted.index);
  const element = typeof api.element === 'function' ? api.element() : null;
  if (!element) return;
  openMedia(element, wanted.label || '', {kind: 'reference', returnState});
 }

 function openMedia(source, label, options) {
  if (!source) return;
  const view = overlay();
  const element = source.tagName === 'IMG' || source.tagName === 'VIDEO' ? source : null;
  if (!element) return;
  const same = current && current.element === element && !view.hidden;
  if (same) { updateTitle(); showControls(); return; }
  const kind = options?.kind || (element.closest?.('#target-stage') ? 'target' : 'reference');
  const wasPlaying = element.tagName === 'VIDEO' && !element.paused && !element.ended;
  detach({pauseVideo: true});
  current = {
   element,
   parent: element.parentNode,
   next: element.nextSibling,
   owned: element.tagName === 'IMG' && !source.closest?.('.r2v-media-viewer'),
   label: label || element.alt || '',
   kind,
   title: options?.title || '',
  };
  // 图片在预览层创建新节点，优先取原图 fullSrc/r2vSrc 并开启异步解码；视频移动原节点保留进度与监听。
  if (current.owned) {
   current.original = element;
   const large = doc.createElement('img');
   large.decoding = 'async';
   large.src = element.dataset?.fullSrc || element.dataset?.r2vSrc || element.currentSrc || element.src;
   large.alt = current.label;
   current.element = large;
  }
  const role = kind === 'target' ? 'target' : 'reference';
  view._content.dataset.r2vRole = role;
  if (current.element.tagName === 'VIDEO' || current.element.tagName === 'AUDIO') {
   current.element.dataset.r2vImmersiveRole = role;
  }
  view._content.replaceChildren(current.element);
  if (wasPlaying && current.element.paused) {
   try { current.element.play?.()?.catch?.(() => {}); } catch (_) {}
  }
  view.hidden = false;
  doc.body.classList.add(CLASS);
  doc.body.classList.add(FOCUS);
  cachedCanvasRect = null;
  // 焦点必须离开「放大画面」按钮：按钮保持焦点时浏览器会把空格当按钮点击，
  // 结果是收起放大层而不是播放/暂停（真机可复现）。焦点落到内容层后，
  // 键事件 target 不再是 button，页面的空格/方向键快捷键才会生效。
  const focused = doc.activeElement;
  const selection = doc.getSelection?.();
  current.returnState = options?.returnState || {
   focus: focused,
   scroll: focused?.scrollTop,
   range: focused?.isContentEditable && selection?.rangeCount &&
    focused.contains(selection.anchorNode) && focused.contains(selection.focusNode)
    ? selection.getRangeAt(0).cloneRange() : null,
  };
  view._content.tabIndex = -1;
  try { view._content.focus({preventScroll: true}); } catch (error) { view._content.focus?.(); }
  setMode('fit');
  updateTitle();
  startProgress(current.element);
  updateButton();
  showControls();
 }

 function closeMediaOnly(notify) {
  const view = doc.getElementById(VIEWER_ID);
  if (!current || !view) return;
  const state = current.returnState;
  const returnFocus = state?.focus;
  const element = current.element;
  // 先立刻隐藏遮罩与样式类，做到视觉退出零延迟，再归还节点。
  view.hidden = true;
  doc.body.classList.remove(CLASS, FOCUS, 'media-overlay', 'expanded-media');
  hideControls();
  detach({pauseVideo: false});
  delete view.dataset.fit;
  delete view.dataset.collapsed;
  collapsed = false;
  view._fold.textContent = '收起';
  view._progress.hidden = true;
  // 关闭时把焦点交回原舞台，避免焦点掉到 body（空格快捷键会失效）。
  if (notify !== false) {
   const stage = element?.closest?.('#target-stage, #reference-stage, .reference-focus-content');
   if (returnFocus?.isConnected && editableTarget(returnFocus)) {
    returnFocus.focus({preventScroll: true});
    if (state.range?.startContainer?.isConnected && state.range.endContainer?.isConnected) {
     const selection = doc.getSelection?.();
     selection?.removeAllRanges();
     selection?.addRange(state.range);
    }
    if (Number.isFinite(state.scroll)) returnFocus.scrollTop = state.scroll;
   } else if (stage) {
    stage.tabIndex = -1;
    try { stage.focus({preventScroll: true}); } catch (error) { stage.focus?.(); }
   } else if (returnFocus && returnFocus.isConnected) {
    try { returnFocus.focus({preventScroll: true}); } catch (error) { returnFocus.focus?.(); }
   }
  }
 }

 function closePreview() {
  if (!current) return;
  closeMediaOnly(true);
  doc.body.classList.remove(CLASS, FOCUS, 'media-overlay', 'expanded-media');
  hideControls();
  updateButton();
 }

 function toggle() { current ? closePreview() : openTarget(); }

 function openTarget() {
  const stage = doc.getElementById('target-stage') || doc.querySelector('.stage video')?.closest('.stage');
  const video = stage?.querySelector('video') || null;
  if (video) openMedia(video, '目标视频', {kind: 'target'});
 }

 async function toggleFullscreen() {
  const view = doc.getElementById(VIEWER_ID);
  if (!current) openTarget();
  const target = (current && view && !view.hidden) ? view : (doc.querySelector('.review-media') || null);
  if (!target) return;
  try {
   if (doc.fullscreenElement) await doc.exitFullscreen();
   else if (target.requestFullscreen) await target.requestFullscreen();
  } catch (_) { /* 系统全屏不可用时保留窗口级预览 */ }
 }

 function updateButton() {
  const node = doc.getElementById('expand');
  if (!node) return;
  node.textContent = current ? '关闭预览' : '放大画面';
  node.setAttribute('aria-pressed', String(!!current));
 }

 function editableTarget(target) {
  return /^(INPUT|TEXTAREA|SELECT)$/.test(target?.tagName || '') || target?.isContentEditable;
 }

 function bindDrag(view) {
  const canvas=view._canvas;let suppressClick=false;
  canvas.addEventListener('pointerdown',event=>{
   if(event.button!==0 || (mode==='fit' && scale<=1))return;
   suppressClick=false;drag={id:event.pointerId,x:event.clientX,y:event.clientY,tx,ty,moved:false};
  });
  canvas.addEventListener('pointermove',event=>{
   if(!drag||drag.id!==event.pointerId)return;
   const dx=event.clientX-drag.x,dy=event.clientY-drag.y;
   if(!drag.moved&&Math.hypot(dx,dy)<5)return;
   if(!drag.moved){drag.moved=true;try{canvas.setPointerCapture(event.pointerId)}catch(_){}}
   tx=drag.tx+dx;ty=drag.ty+dy;applyTransform();event.preventDefault();
  });
  const stop=event=>{if(!drag||drag.id!==event.pointerId)return;suppressClick=drag.moved;drag=null;try{if(canvas.hasPointerCapture(event.pointerId))canvas.releasePointerCapture(event.pointerId)}catch(_){}};
  canvas.addEventListener('pointerup',stop);canvas.addEventListener('pointercancel',stop);
  canvas.addEventListener('click',event=>{if(!suppressClick)return;event.preventDefault();event.stopImmediatePropagation();suppressClick=false;},true);
  canvas.addEventListener('wheel',event=>{event.preventDefault();zoom(Math.exp(-Math.max(-100,Math.min(100,event.deltaY))*.003),event.clientX,event.clientY);},{passive:false});
  canvas.addEventListener('dblclick',event=>{
   event.stopPropagation();
   if (mode !== 'fit' || scale !== 1) setMode('fit');
   else zoom(2, event.clientX, event.clientY);
  });
  // Safari exposes trackpad pinch as gesture events. Chromium uses wheel.
  let gestureScale = 1;
  canvas.addEventListener('gesturestart', event => { gestureScale = 1; event.preventDefault(); });
  canvas.addEventListener('gesturechange', event => {
   event.preventDefault();
   if (event.scale > 0) {
    zoom(event.scale / gestureScale, event.clientX, event.clientY);
    gestureScale = event.scale;
   }
  });
  if (root.ResizeObserver) new root.ResizeObserver(() => { cachedCanvasRect = null; }).observe(canvas);
 }

 function notifyResize() {
  if (resizeRaf !== null && typeof root.cancelAnimationFrame === 'function') {
   root.cancelAnimationFrame(resizeRaf);
   resizeRaf = null;
  }
  resizeRaf = (root.requestAnimationFrame || (fn => { fn(); return null; }))(() => {
   resizeRaf = null;
   root.dispatchEvent?.(new (root.Event || function (t) { return {type: t}; })('resize'));
  });
 }

 function bind() {
  if (doc._r2vImmersiveBound) return;
  doc._r2vImmersiveBound = true;
  const view = overlay();
  bindDrag(view);
  const expandButton = doc.getElementById('expand');
  if (expandButton) {
   // 清除 client.js 遗留的 onclick（media-overlay），避免点击「放大画面」叠加两层弹层。
   expandButton.onclick = null;
   expandButton.addEventListener('mousedown', event => {
    if (editableTarget(doc.activeElement)) event.preventDefault();
   });
   expandButton.addEventListener('click', toggle);
  }
  doc.addEventListener('keydown', event => {
   if (event.isComposing || event.key !== 'Escape' || !current) return;
   event.preventDefault();
   event.stopImmediatePropagation?.();
   if (doc.fullscreenElement) doc.exitFullscreen?.().catch?.(() => {});
   closePreview();
  }, true);
  doc.addEventListener('keydown', event => {
   if (event.isComposing) return;
   if (event.key === 'Escape') {
    if (current) {
     event.preventDefault();
     if (doc.fullscreenElement) doc.exitFullscreen?.().catch?.(() => {});
     closePreview();
    }
    return;
   }
   if (event.metaKey || event.ctrlKey || event.altKey || event.defaultPrevented) return;
   if ((event.key === 'f' || event.key === 'F') && current && !editableTarget(event.target)) {
    event.preventDefault();
    toggleFullscreen();
    return;
   }
   if (current && !editableTarget(event.target)) {
    const activeVideo = current.element?.tagName === 'VIDEO' ? current.element : null;
    const seekPreviewVideo = delta => {
     if (!activeVideo || !Number.isFinite(activeVideo.duration)) return false;
     activeVideo.currentTime = Math.max(0, Math.min(activeVideo.duration, (activeVideo.currentTime || 0) + delta));
     syncProgress();
     showControls();
     return true;
    };
    const lowerKey = (event.key || '').toLowerCase();
    if (!event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey && (lowerKey === 'q' || lowerKey === 'e')) {
     if (seekPreviewVideo(lowerKey === 'q' ? -1 : 1)) { event.preventDefault(); return; }
    }
    if ((event.key === 'ArrowLeft' || event.key === 'ArrowRight') && activeVideo && (current.kind === 'target' || event.altKey || event.shiftKey)) {
     const step = event.shiftKey ? 0.5 : (window.pearFrame?.(activeVideo) || 0.04);
     if (seekPreviewVideo((event.key === 'ArrowLeft' ? -1 : 1) * step)) { event.preventDefault(); return; }
    }
    if (event.key === 'ArrowLeft' || lowerKey === 'a') {
     const pos = navPosition();
     if (current.kind === 'reference' && pos > 0) { event.preventDefault(); navigate(-1); return; }
    }
    if (event.key === 'ArrowRight' || lowerKey === 'd') {
     const pos = navPosition();
     const items = navItems();
     if (current.kind === 'reference' && pos >= 0 && pos < items.length - 1) {
      event.preventDefault(); navigate(1); return;
     }
    }
   }
   if (!current || editableTarget(event.target)) return;
   if (event.key === '+' || event.key === '=') { zoom(1.25); return; }
   if (event.key === '-') { zoom(0.8); return; }
   if (event.key === '0') { setMode('fit'); resetZoom(); return; }
   if (current) showControls();
  });
  // 图片原弹层与参考图卡片都改走统一预览器。
  doc.addEventListener('click', event => {
   const img = event.target?.closest?.('img');
   if (!img || img.closest('#r2v-media-viewer')) return;
   if (img.id === 'large-image' || img.closest('.stage') || img.closest('.refcard')) {
    event.preventDefault();
    event.stopPropagation();
    openMedia(img, img.alt || '参考图片');
   }
  }, true);
  doc.addEventListener('dblclick', event => {
   const stageNode = event.target?.closest?.('.stage');
   if (!stageNode || stageNode.closest('#r2v-media-viewer')) return;
   // 点击/双击视频画面只控制播放暂停，不再误放大；图片仍支持双击预览。
   if (event.target?.tagName === 'VIDEO' || stageNode.querySelector('video')) return;
   const media = stageNode.querySelector('video,img');
   if (media && media.tagName === 'IMG') {
    event.preventDefault();
    event.stopPropagation();
    openMedia(media, media.alt || '媒体');
   }
  }, true);
  doc.addEventListener('keydown', event => {
   if (!isOn() || event.isComposing || editableTarget(event.target) || event.code!=='Space') return;
   event.preventDefault();event.stopImmediatePropagation();if(!event.repeat)togglePreviewPlayback();
  }, true);
  doc.addEventListener('pointermove', throttledControls);
  doc.addEventListener('focusin', showControls);
  doc.addEventListener('pointerleave', hideControls);
  root.addEventListener?.('resize', () => { cachedCanvasRect = null; });
  const layer = doc.getElementById('image-layer');
  if (layer) layer.hidden = true;
 }

 root.R2VImmersivePreview = {
  enter: openTarget, exit: closePreview, open: openMedia,
  close: closePreview, toggle, toggleFullscreen, bind, isOn, setMode, zoom, reset, resetZoom,
  showControls, hideControls, navigate, setCollapsed,
  collapsed: () => collapsed, navPosition,
  CLASS, FOCUS, CONTROLS,
 };
})(typeof globalThis !== 'undefined' ? globalThis : this);
