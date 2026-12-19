/* 放大层重构验收（复核意见 §1 / §2）
   跑在真实页面 + 真实 MP4/PNG 上，用真实按钮点击，不注入内部对象。

   R 组：参考素材放大 —— 单顶栏/单底栏、上一项/下一项、首末禁用、跨类型切换不残留。
   P 组：目标视频放大 —— 进度显示与拖动、播放状态、收起/展开、退出清理。 */
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';

const url = process.argv[2];
const outDir = process.argv[3] || 'evidence/preview';
if (!url) {
  console.error('用法: node tests/acceptance_preview.mjs <url> [输出目录]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });

const records = [];
const errors = [];
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.on('pageerror', error => errors.push(String(error)));
page.on('console', msg => {
  if (msg.type() !== 'error') return;
  const text = msg.text();
  errors.push(text);
});

function record(id, name, passed, detail) {
  records.push({ id, name, passed: !!passed, detail });
  console.log(`${passed ? 'PASS' : 'FAIL'} ${id} ${name} — ${detail}`);
}

async function shot(name) {
  await page.screenshot({ path: path.join(outDir, name), fullPage: false });
}

await page.goto(url, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined' && tasks.length, null, { timeout: 15000 });
await page.evaluate(() => setPage('review'));
await page.waitForTimeout(400);

/* ---------- R 组：参考素材放大 ---------- */

// 打开第一份参考素材（并排态）。
await page.evaluate(() => openAsset(1));
await page.waitForTimeout(350);
const parallel = await page.evaluate(() => ({
  reference: reference,
  viewerHidden: document.getElementById('reference-viewer')?.hidden,
}));
record('R0', '并排态打开第一份参考素材',
  parallel.reference === 1 && parallel.viewerHidden === false,
  `reference=${parallel.reference} 参考台可见=${!parallel.viewerHidden}`);

// 进入放大层。
await page.evaluate(() => document.querySelector('.reference-focus-open')?.click());
await page.waitForTimeout(450);
const entered = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  const top = view?.querySelectorAll('.r2v-media-topbar').length || 0;
  const bottom = view?.querySelectorAll('.r2v-media-bottom').length || 0;
  const legacy = document.querySelectorAll('.reference-focus-layer:not([hidden])').length;
  const toolbars = view?.querySelectorAll('.r2v-media-toolbar').length || 0;
  return {
    on: !!window.R2VImmersivePreview?.isOn?.(),
    hidden: view?.hidden,
    top, bottom, toolbars, legacy,
    title: view?.querySelector('.r2v-media-title')?.textContent?.trim(),
    backHidden: view?.querySelector('.r2v-media-back')?.hidden,
    topbarRect: view?.querySelector('.r2v-media-topbar')?.getBoundingClientRect(),
    canvasRect: view?.querySelector('.r2v-media-canvas')?.getBoundingClientRect(),
    bottomRect: view?.querySelector('.r2v-media-bottom')?.getBoundingClientRect(),
  };
});
const singleChrome = entered.top === 1 && entered.bottom === 1 && entered.toolbars === 0 && entered.legacy === 0;
const noOverlap = entered.topbarRect && entered.canvasRect && entered.bottomRect
  && entered.topbarRect.bottom <= entered.canvasRect.top + 0.5
  && entered.canvasRect.bottom <= entered.bottomRect.top + 0.5;
record('R1', '放大层只有一套顶栏与一套底栏，且不压住画布',
  entered.on && singleChrome && noOverlap,
  `顶栏=${entered.top} 底栏=${entered.bottom} 旧工具条=${entered.toolbars} 旧独立层=${entered.legacy} ` +
  `纵向不重叠=${noOverlap}`);
record('R2', '顶栏标题显示参考素材序号与总数',
  /参考素材\s*1\s*\/\s*3/.test(entered.title || '') && entered.backHidden === false,
  `标题="${entered.title}" 返回按钮可见=${!entered.backHidden}`);
await shot('R1-参考素材放大.png');

// 首项：上一项禁用、下一项可用。
const first = await page.evaluate(() => ({
  prev: document.querySelector('.r2v-media-nav')?.disabled,
  next: document.querySelectorAll('.r2v-media-nav')[1]?.disabled,
  duration: (() => {
    const v = document.querySelector('.r2v-media-content video');
    return v ? v.duration : null;
  })(),
}));
record('R3', '首项时上一项禁用、下一项可用',
  first.prev === true && first.next === false,
  `上一项禁用=${first.prev} 下一项禁用=${first.next} 时长=${first.duration}`);

// 下一项：切到第二个视频，旧视频必须暂停且离开 DOM。
const beforeSwitch = await page.evaluate(() => {
  const v = document.querySelector('.r2v-media-content video');
  if (v) { v.currentTime = 1.2; v.play?.().catch(() => {}); }
  window.__oldVideo = v;
  return { src: v?.currentSrc || v?.src, duration: v?.duration };
});
await page.waitForTimeout(250);
await page.evaluate(() => document.querySelectorAll('.r2v-media-nav')[1].click());
await page.waitForTimeout(600);
const second = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  const v = view?.querySelector('.r2v-media-content video');
  return {
    title: view?.querySelector('.r2v-media-title')?.textContent?.trim(),
    duration: v?.duration,
    sameNode: !!(v && window.__oldVideo && v === window.__oldVideo),
    oldPaused: window.__oldVideo ? window.__oldVideo.paused : null,
    oldDetached: window.__oldVideo ? !document.contains(window.__oldVideo) : null,
    prevDisabled: view?.querySelector('.r2v-media-nav')?.disabled,
    nextDisabled: view?.querySelectorAll('.r2v-media-nav')[1]?.disabled,
    scale: view?.querySelector('.r2v-media-content')?.style.transform,
    stillOpen: !view?.hidden,
  };
});
record('R4', '下一项切到第二个视频：标题、时长更新，旧视频暂停并移出',
  /参考素材\s*2\s*\/\s*3/.test(second.title || '') && Number(second.duration) === 5 &&
  second.sameNode === false && second.oldPaused === true && second.oldDetached === true &&
  second.stillOpen === true,
  `标题="${second.title}" 时长=${second.duration} 同一节点=${second.sameNode} ` +
  `旧视频暂停=${second.oldPaused} 旧节点已移出=${second.oldDetached} 放大层保持打开=${second.stillOpen}`);
record('R5', '切换素材后缩放/拖动复位',
  /scale\(1\)/.test(second.scale || '') && /translate\(0px,\s*0px\)/.test(second.scale || ''),
  `transform=${second.scale}`);
await shot('R2-下一项-第二个视频.png');

// 末项：切到图片，下一项必须禁用。
await page.evaluate(() => document.querySelectorAll('.r2v-media-nav')[1].click());
await page.waitForTimeout(500);
const third = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  return {
    title: view?.querySelector('.r2v-media-title')?.textContent?.trim(),
    hasImage: !!view?.querySelector('.r2v-media-content img'),
    hasVideo: !!view?.querySelector('.r2v-media-content video'),
    prevDisabled: view?.querySelector('.r2v-media-nav')?.disabled,
    nextDisabled: view?.querySelectorAll('.r2v-media-nav')[1]?.disabled,
    progressHidden: view?.querySelector('.r2v-media-progress')?.hidden,
  };
});
record('R6', '末项为图片：下一项禁用，不循环，进度条隐藏',
  /参考素材\s*3\s*\/\s*3/.test(third.title || '') && third.hasImage && !third.hasVideo &&
  third.nextDisabled === true && third.prevDisabled === false && third.progressHidden === true,
  `标题="${third.title}" 图片=${third.hasImage} 视频=${third.hasVideo} ` +
  `下一项禁用=${third.nextDisabled} 进度条隐藏=${third.progressHidden}`);
await shot('R3-末项-参考图片.png');

// 末项再点一次下一项：不应发生任何切换。
const beforeNoop = await page.evaluate(() => document.querySelector('.r2v-media-title')?.textContent?.trim());
await page.evaluate(() => document.querySelectorAll('.r2v-media-nav')[1].click());
await page.waitForTimeout(250);
const noop = await page.evaluate(() => document.querySelector('.r2v-media-title')?.textContent?.trim());
record('R7', '末项再点下一项不跳转（不循环）', beforeNoop === noop, `${beforeNoop} → ${noop}`);

// 返回上一项：图片回到第二个视频。
await page.evaluate(() => document.querySelector('.r2v-media-nav').click());
await page.waitForTimeout(550);
const backOne = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  return {
    title: view?.querySelector('.r2v-media-title')?.textContent?.trim(),
    hasVideo: !!view?.querySelector('.r2v-media-content video'),
    progressHidden: view?.querySelector('.r2v-media-progress')?.hidden,
  };
});
record('R8', '上一项从图片回到视频，进度条重新出现',
  /参考素材\s*2\s*\/\s*3/.test(backOne.title || '') && backOne.hasVideo && backOne.progressHidden === false,
  `标题="${backOne.title}" 视频=${backOne.hasVideo} 进度条隐藏=${backOne.progressHidden}`);

// 返回并排核对：退出放大层，参考台归位。
await page.evaluate(() => document.querySelector('.r2v-media-back')?.click());
await page.waitForTimeout(400);
const exited = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  const stage = document.querySelector('#reference-stage video, #reference-stage img');
  return {
    on: !!window.R2VImmersivePreview?.isOn?.(),
    hidden: view?.hidden,
    stageHasMedia: !!stage,
    mediaInContent: !!view?.querySelector('.r2v-media-content video, .r2v-media-content img'),
  };
});
record('R9', '返回并排核对后放大层关闭、媒体回到参考台',
  exited.on === false && exited.hidden === true && exited.stageHasMedia && !exited.mediaInContent,
  `放大中=${exited.on} 层隐藏=${exited.hidden} 参考台有媒体=${exited.stageHasMedia} 层内残留=${exited.mediaInContent}`);

/* ---------- P 组：目标视频放大与进度 ---------- */

await page.evaluate(() => document.getElementById('expand').click());
await page.waitForTimeout(600);
const progress0 = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  const v = view?.querySelector('.r2v-media-content video');
  const range = view?.querySelector('.r2v-media-range');
  return {
    isTarget: view?.querySelector('.r2v-media-content')?.dataset?.r2vRole,
    title: view?.querySelector('.r2v-media-title')?.textContent?.trim(),
    progressHidden: view?.querySelector('.r2v-media-progress')?.hidden,
    rangeMax: range?.max,
    shownNow: view?.querySelector('.r2v-media-time')?.textContent?.trim(),
    shownTotal: [...(view?.querySelectorAll('.r2v-media-time') || [])].at(-1)?.textContent?.trim(),
    duration: v?.duration,
    backHidden: view?.querySelector('.r2v-media-back')?.hidden,
    navHidden: [...(view?.querySelectorAll('.r2v-media-nav') || [])].every(n => n.hidden),
  };
});
record('P1', '目标视频放大：进度区出现且时间与真实视频一致',
  progress0.isTarget === 'target' && progress0.progressHidden === false &&
  Number(progress0.rangeMax) === Number(progress0.duration) &&
  Number(progress0.shownTotal) === Number(progress0.duration) - 0 && Number(progress0.shownTotal) > 0,
  `角色=${progress0.isTarget} 进度条隐藏=${progress0.progressHidden} 总时长显示=${progress0.shownTotal} 实际=${progress0.duration}`);
record('P2', '目标视频不显示参考导航与返回按钮',
  progress0.backHidden === true && progress0.navHidden === true,
  `返回按钮隐藏=${progress0.backHidden} 导航隐藏=${progress0.navHidden}`);
await shot('P1-目标视频进度条.png');

// 播放后进度跟随；拖动到 1.5s 后恢复播放。
await page.evaluate(() => {
  const v = document.querySelector('.r2v-media-content video');
  v.currentTime = 0;
  return v.play().catch(() => {});
});
await page.waitForTimeout(700);
const playing = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  const v = view.querySelector('.r2v-media-content video');
  return {
    paused: v.paused,
    currentTime: v.currentTime,
    browserNow: Number(view.querySelector('.r2v-media-time')?.textContent),
  };
});
const follows = !playing.paused && playing.currentTime > 0.2 &&
  Math.abs(playing.browserNow - playing.currentTime) < 0.25;
record('P3', '播放时进度显示跟随真实 currentTime（误差 < 0.25s）',
  follows,
  `playing=${!playing.paused} currentTime=${playing.currentTime.toFixed(3)} 页面显示=${playing.browserNow.toFixed(3)}`);

const seek = await page.evaluate(async () => {
  const view = document.getElementById('r2v-media-viewer');
  const v = view.querySelector('.r2v-media-content video');
  const range = view.querySelector('.r2v-media-range');
  const wasPlaying = !v.paused;
  // 模拟真实拖动：pointerdown 先暂停，input 改时间，pointerup 恢复。
  range.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, pointerId: 1 }));
  range.value = '1.5';
  range.dispatchEvent(new Event('input', { bubbles: true }));
  const duringPaused = v.paused;
  range.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 1 }));
  // 松手瞬间读位置：恢复播放后时间会继续前进，用 350ms 后的值判断跳转是否准确是错的。
  const atRelease = v.currentTime;
  await new Promise(r => setTimeout(r, 350));
  return {
    wasPlaying, duringPaused, atRelease,
    currentTime: v.currentTime,
    resumed: !v.paused,
  };
});
record('P4', '拖动进度条跳转，播放中的拖动结束后恢复播放',
  Math.abs(seek.atRelease - 1.5) < 0.2 && seek.wasPlaying && seek.duringPaused &&
  seek.resumed && seek.currentTime > seek.atRelease,
  `拖动前播放=${seek.wasPlaying} 拖动中暂停=${seek.duringPaused} 松手位置=${seek.atRelease.toFixed(3)} ` +
  `0.35s 后=${seek.currentTime.toFixed(3)}（在前进） 恢复播放=${seek.resumed}`);

// 暂停状态拖动：结束后必须保持暂停。
const pausedSeek = await page.evaluate(async () => {
  const view = document.getElementById('r2v-media-viewer');
  const v = view.querySelector('.r2v-media-content video');
  const range = view.querySelector('.r2v-media-range');
  v.pause();
  await new Promise(r => setTimeout(r, 120));
  range.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, pointerId: 2 }));
  range.value = '0.6';
  range.dispatchEvent(new Event('input', { bubbles: true }));
  range.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 2 }));
  await new Promise(r => setTimeout(r, 300));
  return { paused: v.paused, currentTime: v.currentTime };
});
record('P5', '暂停状态拖动后仍保持暂停',
  pausedSeek.paused === true && Math.abs(pausedSeek.currentTime - 0.6) < 0.3,
  `暂停=${pausedSeek.paused} 位置=${pausedSeek.currentTime.toFixed(3)}`);

// 收起：工具按钮不占画面，只剩进度条与展开入口。
await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  view.querySelector('.r2v-media-fold').click();
});
await page.waitForTimeout(350);
const folded = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  const visible = sel => [...view.querySelectorAll(sel)].filter(n => n.offsetParent !== null).length;
  return {
    collapsed: view.dataset.collapsed,
    toolsVisible: visible('.r2v-media-tool'),
    progressVisible: visible('.r2v-media-progress'),
    foldLabel: view.querySelector('.r2v-media-fold')?.textContent?.trim(),
    rowHeight: view.querySelector('.r2v-media-row')?.getBoundingClientRect().height,
    canvasHeight: view.querySelector('.r2v-media-canvas')?.getBoundingClientRect().height,
    viewport: window.innerHeight,
  };
});
record('P6', '收起后工具按钮消失，保留细进度条与展开入口',
  folded.collapsed === '1' && folded.toolsVisible === 0 && folded.progressVisible === 1 &&
  folded.foldLabel === '展开' && folded.rowHeight <= 30,
  `收起=${folded.collapsed} 工具可见=${folded.toolsVisible} 进度可见=${folded.progressVisible} ` +
  `按钮="${folded.foldLabel}" 底栏行高=${folded.rowHeight?.toFixed(1)}`);
await shot('P2-收起态.png');

await page.evaluate(() => document.querySelector('.r2v-media-fold').click());
await page.waitForTimeout(300);
const unfolded = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  const visible = sel => [...view.querySelectorAll(sel)].filter(n => n.offsetParent !== null).length;
  return { toolsVisible: visible('.r2v-media-tool'), foldLabel: view.querySelector('.r2v-media-fold')?.textContent?.trim() };
});
record('P7', '展开后工具按钮恢复',
  unfolded.toolsVisible === 6 && unfolded.foldLabel === '收起',
  `工具可见=${unfolded.toolsVisible} 按钮="${unfolded.foldLabel}"`);

// 自动隐藏：鼠标静止后控件淡出；聚焦控制区时不隐藏。
await page.mouse.move(700, 500);
await page.waitForTimeout(2400);
const hiddenState = await page.evaluate(() => document.body.classList.contains('immersive-controls'));
await page.mouse.move(720, 520);
await page.waitForTimeout(200);
const shownState = await page.evaluate(() => document.body.classList.contains('immersive-controls'));
record('P8', '鼠标静止自动收起控件，移动后重新出现',
  hiddenState === false && shownState === true,
  `静止后可见=${hiddenState} 移动后可见=${shownState}`);

await page.evaluate(() => document.querySelector('.r2v-media-fold').focus());
await page.waitForTimeout(2400);
const focusKept = await page.evaluate(() => ({
  visible: document.body.classList.contains('immersive-controls'),
  focused: document.activeElement?.className || '',
}));
record('P9', '焦点在控制区时不自动隐藏',
  focusKept.visible === true,
  `2.4s 后仍可见=${focusKept.visible} 焦点=${focusKept.focused}`);

// 反复放大/关闭，检查进度监听与计时器没有堆积。
const churn = await page.evaluate(async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  for (let i = 0; i < 12; i += 1) {
    window.R2VImmersivePreview.open(document.querySelector('#target-stage video'), '目标视频', { kind: 'target' });
    await wait(60);
    window.R2VImmersivePreview.exit();
    await wait(60);
  }
  await wait(200);
  window.R2VImmersivePreview.open(document.querySelector('#target-stage video'), '目标视频', { kind: 'target' });
  await wait(300);
  const view = document.getElementById('r2v-media-viewer');
  const v = view.querySelector('.r2v-media-content video');
  const t1 = Number(view.querySelector('.r2v-media-time').textContent);
  v.currentTime = 1.1;
  await wait(300);
  const t2 = Number(view.querySelector('.r2v-media-time').textContent);
  return { t1, t2, on: window.R2VImmersivePreview.isOn() };
});
record('P10', '反复放大/关闭 12 次后进度仍在更新（无监听堆积或失效）',
  churn.on === true && Math.abs(churn.t2 - 1.1) < 0.35,
  `重开后进度 ${churn.t1.toFixed(3)} → 设定 1.1 → 显示 ${churn.t2.toFixed(3)}`);

await page.evaluate(() => window.R2VImmersivePreview.exit());
await page.waitForTimeout(300);
const cleaned = await page.evaluate(() => {
  const view = document.getElementById('r2v-media-viewer');
  const v = document.querySelector('#target-stage video');
  return {
    hidden: view?.hidden,
    contentEmpty: (view?.querySelector('.r2v-media-content')?.childElementCount || 0) === 0,
    stageHasVideo: !!v,
    collapsed: view?.dataset.collapsed,
  };
});
record('P11', '退出后放大层清空、视频回到舞台、收起态复位',
  cleaned.hidden === true && cleaned.contentEmpty && cleaned.stageHasVideo && !cleaned.collapsed,
  `层隐藏=${cleaned.hidden} 内容已清空=${cleaned.contentEmpty} 舞台有视频=${cleaned.stageHasVideo} 收起态=${cleaned.collapsed || '无'}`);

const passed = records.filter(r => r.passed).length;
const summary = {
  generated_at: new Date().toISOString(),
  url,
  passed,
  total: records.length,
  browserErrors: errors,
  records,
};
fs.writeFileSync(path.join(outDir, 'preview-results.json'), JSON.stringify(summary, null, 2));

const md = [
  '# 放大层验收结果（参考素材导航 + 目标视频进度/折叠）',
  '',
  `- 生成时间：${summary.generated_at}`,
  `- 通过：${passed} / ${records.length}`,
  `- 浏览器错误：${errors.length}`,
  '',
  '| 编号 | 断言 | 结果 | 实测 |',
  '|---|---|---|---|',
  ...records.map(r => `| ${r.id} | ${r.name} | ${r.passed ? 'PASS' : 'FAIL'} | ${r.detail} |`),
  '',
];
fs.writeFileSync(path.join(outDir, 'preview-results.md'), md.join('\n'), 'utf8');

await browser.close();
console.log(`\n通过 ${passed}/${records.length}，浏览器错误 ${errors.length}`);
if (errors.length) console.log(errors.slice(0, 5).join('\n'));
process.exit(passed === records.length && errors.length === 0 ? 0 : 1);
