/* R2V 素材卡片性能护栏：缩略图懒加载 + 异步解码 + 并发限制 + 未变化卡片复用。
   只优化呈现，不改变素材顺序、选中状态和点击事件。 */
(() => {
  const doc = document;
  const MAX_CONCURRENT = 2;
  const queue = [];
  let active = 0, lastSignature = null, cachedCards = null;
  let observer = null;
  // 只让接近可见区域的图片进入队列；切题时清空失效队列与观察器（复核 P1）。
  function resetLoading() {
    queue.length = 0;
    if (observer) { try { observer.disconnect(); } catch (_) {} observer = null; }
  }

  function signature() {
    // 顶层 const task 不挂 window；优先用 review.html 暴露的 r2vTask。
    const current = typeof window.r2vTask === 'function' ? window.r2vTask()
      : (typeof window.task === 'function' ? window.task() : null);
    const assets = current?.assets || [];
    return assets.map(a => [a.id, a.url, a.fileId, a.version, a.status].join('|')).join(';');
  }

  function pump() {
    while (active < MAX_CONCURRENT && queue.length) {
      const image = queue.shift();
      if (!image.isConnected) continue;
      const src = image.dataset.r2vSrc;
      if (!src) continue;
      active += 1;
      const preload = new Image();
      preload.decoding = 'async';
      const done = () => {
        image.src = src;
        delete image.dataset.r2vSrc;
        active -= 1;
        pump();
      };
      preload.onload = done;
      preload.onerror = done;
      preload.src = src;
    }
  }

  function lazyLoad(container) {
    const images = [...container.querySelectorAll('img')];
    const visible = container.offsetWidth > 0 && !container.closest('[hidden]');
    for (const image of images) {
      if (image.dataset.r2vPrepared) continue;
      image.dataset.r2vPrepared = '1';
      image.loading = 'lazy';
      image.decoding = 'async';
      if (!image.src || !visible) continue;
      image.dataset.r2vSrc = image.src;
      image.removeAttribute('src');
    }
    if (!visible) return;
    const pending = images.filter(image => image.dataset.r2vSrc);
    if (!pending.length) return;
    if (window.IntersectionObserver) {
      // 观察器只负责把「接近可见」的图片送入队列，不再预先全量入队。
      if (!observer) {
        observer = new IntersectionObserver(entries => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            observer.unobserve(entry.target);
            const image = entry.target;
            if (image.dataset.r2vSrc && !queue.includes(image)) queue.push(image);
          }
          pump();
        }, {root: container, rootMargin: '120px'});
      }
      pending.forEach(image => observer.observe(image));
    } else {
      // 无观察器时按几何位置近似可见区域，仍不全量入队。
      const hostTop = container.getBoundingClientRect?.().top || 0;
      const hostBottom = hostTop + (container.clientHeight || 0);
      for (const image of pending) {
        const rect = image.getBoundingClientRect?.();
        if (!rect || (rect.bottom >= hostTop - 120 && rect.top <= hostBottom + 120))
          queue.push(image);
      }
      pump();
    }
  }

  doc.addEventListener('pearcy-page-change', event => {
    if (event?.detail?.page !== 'review') return;
    const container = doc.getElementById('review-assets');
    if (container) requestAnimationFrame(() => lazyLoad(container));
  });

  const original = window.renderReview;
  if (typeof original !== 'function') return;
  window.renderReview = function (...args) {
    const key = signature();
    const container = doc.getElementById('review-assets');
    original.apply(this, args);
    if (!container) return;
    if (key !== null && key === lastSignature && cachedCards && cachedCards.length) {
      // 素材身份未变：同步最新的选中状态后再复用原卡片节点，避免选中高亮卡住。
      const freshSelected = new Set(
        [...container.children]
          .filter(node => node.classList?.contains('selected'))
          .map(node => node.dataset?.index ?? '')
      );
      for (const card of cachedCards) {
        card.classList?.toggle('selected', freshSelected.has(card.dataset?.index ?? ''));
      }
      container.replaceChildren(...cachedCards);
    } else {
      resetLoading();  // 切题：丢弃上一题的失效队列与观察器，防止内存增长。
      lastSignature = key;
      cachedCards = [...container.children];
    }
    lazyLoad(container);
  };
})();
