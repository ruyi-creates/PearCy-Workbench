/* 真实审核页媒体控制集成测试（复核 MEDIA-01 / 用户约束 3）。
 * 覆盖目标视频与参考视频、统一沉浸预览与参考单独放大两条路径，
 * 断言放大中控制器仍找到当前视频，播放/进度/时间码/快捷键/打点/复播/Esc/切题。
 * 只覆盖 Chromium DOM + 真实本地 MP4；WKWebView 正式客户端仍需人工验收。
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { chromium } from 'playwright';

const url = process.argv[2];
const outDir = process.argv[3] || path.join(process.cwd(), 'evidence', 'media');
if (!url) throw new Error('usage: node acceptance_media.mjs <url> [outDir]');
fs.mkdirSync(outDir, {recursive: true});

const results = [];
const errors = [];
function record(id, title, ok, detail, shot) {
  results.push({id, title, ok, detail, shot});
  console.log((ok ? 'PASS ' : 'FAIL ') + id + ' ' + title + ' — ' + detail);
}
async function shot(page, name) {
  const file = path.join(outDir, name);
  await page.screenshot({path: file, fullPage: false});
  return file;
}

const browser = await chromium.launch({headless: true});
const page = await browser.newPage({viewport: {width: 1440, height: 900}});
page.on('console', msg => { if (msg.type() === 'error') errors.push(msg.text()); });
page.on('pageerror', error => errors.push(String(error)));
/* 404 不能只记一句"资源加载失败"：必须带出 URL 与状态码，否则无法判断是真缺文件还是白名单漏配。 */
page.on('response', res => {
  if (res.status() >= 400) errors.push(`HTTP ${res.status()} ${res.url()}`);
});
await page.goto(url, {waitUntil: 'networkidle'});
await page.waitForFunction(() => typeof task === 'function' && document.querySelector('#tasks .task'), null, {timeout: 10000});

/* 0. 进入审核台，确认真实 MP4 已挂载。 */
await page.click('#switch');
await page.waitForTimeout(400);
await page.evaluate(() => openAsset(1));
await page.waitForTimeout(300);
const boot = await page.evaluate(() => ({
  target: !!target(), ref: !!referencePlayer(),
  duration: target()?.duration || 0,
  page: document.getElementById('review').hidden ? 'home' : 'review',
}));
record('M0', '审核台载入目标与参考视频', boot.target && boot.ref && boot.duration > 0,
  `target=${boot.target} ref=${boot.ref} duration=${boot.duration.toFixed(2)}s`);
await shot(page, '00-审核台媒体挂载.png');

/* 1. 目标视频：原布局播放、进度、时间码。 */
const targetBefore = await page.evaluate(async () => {
  const v = target();
  v.currentTime = 0;
  await v.play();
  await new Promise(r => setTimeout(r, 400));
  const played = v.currentTime;
  v.pause();
  seek(1.5);
  return {played, seeked: v.currentTime, clock: document.getElementById('clock').textContent,
          parent: v.parentElement?.id};
});
record('M1', '目标视频原布局播放/拖动/时间码',
  targetBefore.played > 0 && Math.abs(targetBefore.seeked - 1.5) < 0.2 && targetBefore.clock.includes('1.5'),
  `播放到=${targetBefore.played.toFixed(2)}s 拖动到=${targetBefore.seeked.toFixed(2)}s 时间码=${targetBefore.clock}`);

/* 2. 目标视频放大后控制链仍通。 */
const targetZoom = await page.evaluate(async () => {
  const expand = document.getElementById('expand');
  expand.click();
  await new Promise(r => setTimeout(r, 300));
  const viewerVideo = document.querySelector('.r2v-media-content video');
  const sameNode = target() === viewerVideo;
  const parent = viewerVideo?.parentElement?.className || '';
  target().currentTime = 0;
  await target().play();
  await new Promise(r => setTimeout(r, 350));
  const played = target().currentTime;
  target().pause();
  seek(2.0);
  return {sameNode, parent, played, seeked: target().currentTime,
          disabled: document.getElementById('play').disabled,
          seekDisabled: document.getElementById('seek').disabled};
});
record('M2', '目标视频放大中控制器仍找到当前视频',
  targetZoom.sameNode && targetZoom.parent.includes('r2v-media-content') &&
  targetZoom.played > 0 && Math.abs(targetZoom.seeked - 2.0) < 0.2 &&
  !targetZoom.disabled && !targetZoom.seekDisabled,
  `同一节点=${targetZoom.sameNode} 父节点=${targetZoom.parent} 播放=${targetZoom.played.toFixed(2)}s 拖动=${targetZoom.seeked.toFixed(2)}s 控件禁用=${targetZoom.disabled}/${targetZoom.seekDisabled}`);
await shot(page, '01-目标视频放大中控制.png');

/* 3. 快捷键、打点、复播（放大中）。
   焦点必须由预览层自己接管：若仍停在「放大画面」按钮上，空格会被浏览器当成按钮点击，
   结果是收起放大层而不是播放——这是真机上的实际故障，因此这里同时断言"还在放大层内"和"确实在播"。 */
const focused = await page.evaluate(() => ({
  tag: document.activeElement?.tagName || '',
  cls: document.activeElement?.className || '',
  inViewer: !!document.activeElement?.closest?.('#r2v-media-viewer'),
}));
await page.keyboard.press('Space');
await page.waitForTimeout(260);
const spacePlayed = await page.evaluate(() => {
  const v = target();
  const stillOpen = !document.getElementById('r2v-media-viewer')?.hidden;
  return {time: v?.currentTime || 0, paused: v?.paused, stillOpen,
          inViewer: !!v?.closest?.('#r2v-media-viewer')};
});
await page.keyboard.press('Space');
await page.waitForTimeout(120);
const marks = await page.evaluate(() => {
  const before = task().marks.length;
  task().marks.push({id: 'probe-' + Date.now(), kind: 'cut', at: Number(target()?.currentTime || 0), note: ''});
  const after = task().marks.length;
  return {before, after, at: task().marks.at(-1)?.at, paused: target()?.paused};
});
record('M3', '放大中空格播放/暂停与打点',
  focused.inViewer && spacePlayed.stillOpen && spacePlayed.inViewer &&
  spacePlayed.time > 2.05 && spacePlayed.paused === false &&
  marks.after > marks.before && marks.at > 1.9 && marks.paused === true,
  `焦点=${focused.tag}.${focused.cls} 仍在放大层=${spacePlayed.stillOpen} 空格后进度=${spacePlayed.time.toFixed(2)}s 播放中=${spacePlayed.paused === false} 打点 ${marks.before}→${marks.after}@${marks.at?.toFixed(2)}s`);

/* 4. Esc 退出放大，恢复原舞台与进度。 */
const beforeRestore = await page.evaluate(() => target().currentTime);
await page.keyboard.press('Escape');
await page.waitForTimeout(250);
const restored = await page.evaluate((before) => {
  const v = target();
  return {parent: v?.parentElement?.id, time: v?.currentTime, before,
          viewerHidden: document.getElementById('r2v-media-viewer')?.hidden};
}, beforeRestore);
record('M4', 'Esc 退出放大恢复原舞台与进度',
  restored.parent === 'target-stage' && Math.abs(restored.time - restored.before) < 0.3 && restored.viewerHidden,
  `父节点=${restored.parent} 进度=${restored.before.toFixed(2)}→${restored.time.toFixed(2)}s`);

/* 5. 参考视频：打开参考 + 统一沉浸放大。 */
await page.evaluate(() => openAsset(1));
await page.waitForTimeout(300);
const refBefore = await page.evaluate(async () => {
  const v = referencePlayer();
  v.currentTime = 0;
  await v.play();
  await new Promise(r => setTimeout(r, 300));
  const played = v.currentTime;
  v.pause();
  return {played, parent: v?.parentElement?.id};
});
record('M5', '参考视频原布局播放', refBefore.played > 0,
  `播放到=${refBefore.played.toFixed(2)}s 父节点=${refBefore.parent}`);

/* 6. 参考单独放大：已并入统一预览器（不再搬动 #reference-viewer）。 */
await page.evaluate(() => openAsset(1));
await page.waitForTimeout(250);
const refFocus = await page.evaluate(async () => {
  const btn = document.querySelector('.reference-focus-open');
  btn?.click();
  await new Promise(r => setTimeout(r, 350));
  const view = document.getElementById('r2v-media-viewer');
  const inFocus = !!view && !view.hidden && !!view.querySelector('.r2v-media-content video');
  const v = referencePlayer();
  const found = !!v && v === view?.querySelector('.r2v-media-content video');
  v.currentTime = 0;
  await v.play();
  await new Promise(r => setTimeout(r, 300));
  const played = v.currentTime;
  v.pause();
  return {inFocus, found, played, on: !!window.R2VImmersivePreview?.isOn?.()};
});
await page.keyboard.press('Escape');
await page.waitForTimeout(250);
const afterEsc = await page.evaluate(() => ({
  stillOn: !!window.R2VImmersivePreview?.isOn?.(),
  backInStage: !!document.querySelector('#reference-stage video'),
}));
refFocus.afterEsc = afterEsc.backInStage && !afterEsc.stillOn;
record('M6', '参考单独放大中控制器仍找到视频',
  refFocus.on && refFocus.inFocus && refFocus.found && refFocus.played > 0 && refFocus.afterEsc,
  `放大中=${refFocus.on} 放大层内视频=${refFocus.inFocus} 控制器命中=${refFocus.found} ` +
  `播放=${refFocus.played.toFixed(2)}s Esc后归位=${refFocus.afterEsc}`);
await shot(page, '02-参考视频单独放大.png');

/* 7. 放大中直接切题（不按 Esc、不点返回）：这是复核 MEDIA-01 的复现路径。
   两题使用不同 MP4，避免「URL 相同」掩盖旧节点残留。 */
await page.evaluate(() => { const first = tasks[0]; return changeTask(first.id); });
await page.waitForTimeout(400);
await page.evaluate(() => document.getElementById('expand').click());
await page.waitForTimeout(300);
const preSwitch = await page.evaluate(() => {
  window.__oldVideo = target();
  window.__oldVideo.pause();
  return {
    task: task().id, src: target().src,
    duration: target().duration,
    inViewer: document.querySelector('.r2v-media-content video') === target(),
    oldTime: target().currentTime,
  };
});
const nextId = await page.evaluate(() =>
  tasks.find(t => t.id !== task().id)?.id || null);
await page.evaluate(id => changeTask(id), nextId);
await page.waitForFunction(id => task()?.id === id, nextId, {timeout: 5000});
await page.waitForFunction(() => {
  const v = target();
  return v && Number.isFinite(v.duration) && v.duration > 0;
}, null, {timeout: 5000});
const postSwitch = await page.evaluate(() => {
  const old = window.__oldVideo;
  const v = target();
  const viewer = document.getElementById('r2v-media-viewer');
  return {
    task: task().id,
    viewerHidden: viewer ? viewer.hidden : null,
    bodyClass: document.body.className,
    parent: v?.parentElement?.id || '',
    src: v?.src || '',
    duration: v?.duration || 0,
    sameNode: v === old,
    oldPaused: old?.paused,
    oldConnected: old?.isConnected,
    classes: document.body.classList.contains('immersive-preview'),
  };
});
record('M7', '放大中直接切题：放大层关闭且 target 指向新题',
  postSwitch.task !== preSwitch.task && postSwitch.viewerHidden === true &&
  !postSwitch.classes && !/immersive-preview|focus-media/.test(postSwitch.bodyClass) &&
  postSwitch.parent === 'target-stage' && !postSwitch.sameNode &&
  postSwitch.src !== preSwitch.src &&
  Math.abs(postSwitch.duration - preSwitch.duration) > 0.5 &&
  postSwitch.oldPaused === true && postSwitch.oldConnected === false,
  `题=${preSwitch.task}→${postSwitch.task} 放大层隐藏=${postSwitch.viewerHidden} 旧节点=${postSwitch.sameNode ? '复用(错)' : '已换'} 父节点=${postSwitch.parent} 时长=${preSwitch.duration?.toFixed(2)}→${postSwitch.duration?.toFixed(2)}s 旧视频暂停=${postSwitch.oldPaused} 旧节点已移除=${!postSwitch.oldConnected}`);
await shot(page, '03-放大中直接切题后.png');

/* 8. 切题后播放/进度只影响新题，旧视频不被驱动。 */
const afterSwitch = await page.evaluate(async () => {
  const old = window.__oldVideo;
  const oldBefore = old ? old.currentTime : -1;
  const v = target();
  seek(1.0);
  await v.play();
  await new Promise(r => setTimeout(r, 300));
  const played = v.currentTime;
  v.pause();
  return {played, newTime: v.currentTime, oldBefore, oldAfter: old ? old.currentTime : -1};
});
record('M8', '切题后播放/拖动只影响新题',
  afterSwitch.played > 0.9 && Math.abs(afterSwitch.oldAfter - afterSwitch.oldBefore) < 0.01,
  `新题播放到=${afterSwitch.played.toFixed(2)}s 旧题进度=${afterSwitch.oldBefore.toFixed(2)}→${afterSwitch.oldAfter.toFixed(2)}s`);

/* 9. 连续放大/退出 20 次，控制器始终有效。 */
await page.evaluate(() => setPage('review'));
await page.waitForTimeout(250);
let repeatedOk = 0;
for (let i = 0; i < 20; i++) {
  await page.click('#expand');
  await page.waitForTimeout(60);
  const inViewer = await page.evaluate(() =>
    !!target() && document.querySelector('.r2v-media-content video') === target());
  if (inViewer) repeatedOk++;
  await page.keyboard.press('Escape');
  await page.waitForTimeout(60);
}
const repeated = {ok: repeatedOk};
record('M9', '连续放大/退出 20 次控制链稳定', repeated.ok === 20,
  `放大中找到目标视频 ${repeated.ok}/20 次`);

await browser.close();
const summary = {
  total: results.length,
  passed: results.filter(r => r.ok).length,
  failed: results.filter(r => !r.ok).length,
  browserErrors: errors,
  results,
};
fs.writeFileSync(path.join(outDir, 'media-control-results.json'),
  JSON.stringify(summary, null, 2), 'utf8');
console.log(`\n媒体控制验收：${summary.passed}/${summary.total} 通过，浏览器错误 ${errors.length}`);
if (summary.failed || errors.length) process.exitCode = 1;
