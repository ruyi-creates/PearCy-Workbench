/* 几何验收（复核 §7.3 / 用户约束 5）：真实浏览器测量，不靠截图肉眼判断。
 * 覆盖：无横向文本溢出、按钮可见、末项可滚入视口、放大/并排/恢复三态。
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { chromium } from 'playwright';

const url = process.argv[2];
const outDir = process.argv[3] || path.join(process.cwd(), 'evidence', 'geometry');
if (!url) throw new Error('usage: node acceptance_geometry.mjs <url> [outDir]');
fs.mkdirSync(outDir, {recursive: true});

const results = [];
function record(id, ok, detail) {
  results.push({id, ok, detail});
  console.log((ok ? 'PASS ' : 'FAIL ') + id + ' — ' + detail);
}

const browser = await chromium.launch({headless: true});
const page = await browser.newPage({viewport: {width: 1440, height: 900}});
await page.goto(url, {waitUntil: 'networkidle'});
await page.waitForTimeout(600);

/* G1: 首页任务卡文本不越出卡片。 */
const tasks = await page.evaluate(() => [...document.querySelectorAll('#tasks .task')].map(n => {
  const card = n.getBoundingClientRect();
  const texts = [...n.querySelectorAll('.tno,.tname,.tsub')].map(t => {
    const r = t.getBoundingClientRect();
    return {left: r.left, right: r.right, scrollW: t.scrollWidth, clientW: t.clientWidth};
  });
  return {card: {left: card.left, right: card.right}, texts};
}));
const taskOverflow = tasks.flatMap(t => t.texts.filter(x =>
  x.right > t.card.right + 1 || x.left < t.card.left - 1 || x.scrollW > x.clientW + 2));
record('G1', taskOverflow.length === 0,
  `任务卡 ${tasks.length} 张，溢出文本 ${taskOverflow.length} 处`);

/* G2: 首页诊断按钮 + 审核台主按钮均可见。 */
const homeButtons = await page.evaluate(() => ['download-diagnostics']
  .map(id => { const n = document.getElementById(id);
    return {id, visible: !!n && !n.hidden && n.getBoundingClientRect().height > 0}; }));
await page.click('#switch');
await page.waitForTimeout(400);
const reviewButtons = await page.evaluate(() => ['expand','play','fine-toggle']
  .map(id => { const n = document.getElementById(id); if (!n || n.hidden) return {id, skip: true};
    const r = n.getBoundingClientRect();
    return {id, visible: r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= innerHeight}; })
  .filter(x => !x.skip));
const buttons = [...homeButtons, ...reviewButtons];
record('G2', buttons.every(b => b.visible),
  buttons.map(b => b.id + '=' + b.visible).join(' '));

/* G3: 素材卡下部文字完整，末项能滚入视口。 */
const assets = await page.evaluate(() => {
  const host = document.getElementById('review-assets');
  const cards = [...host.querySelectorAll('.refcard')];
  const clipped = cards.filter(c => c.scrollHeight > c.clientHeight + 2).length;
  const last = cards.at(-1);
  host.scrollLeft = host.scrollWidth;
  host.scrollTop = host.scrollHeight;
  const r = last?.getBoundingClientRect();
  const hr = host.getBoundingClientRect();
  const lastVisible = !!r && r.left >= hr.left - 1 && r.right <= hr.right + 1 &&
                      r.bottom <= hr.bottom + 1;
  return {count: cards.length, clipped, lastVisible,
          scrollW: host.scrollWidth, clientW: host.clientWidth};
});
record('G3', assets.clipped === 0 && assets.lastVisible,
  `素材卡 ${assets.count} 张，裁切 ${assets.clipped} 张，末项可滚入=${assets.lastVisible}`);

/* G4: 参考放大后画布占绝大部分高度，顶栏只有一行、无历史多余层。 */
const focus = await page.evaluate(() => {
  openAsset(1);
  return new Promise(resolve => setTimeout(() => {
    document.querySelector('.reference-focus-open')?.click();
    setTimeout(() => {
      const view = document.getElementById('r2v-media-viewer');
      const top = view?.querySelector('.r2v-media-topbar');
      const canvas = view?.querySelector('.r2v-media-canvas');
      const close = view?.querySelector('.r2v-media-close');
      const legacy = document.querySelectorAll('.reference-focus-layer').length;
      const legacyTools = view?.querySelectorAll('.r2v-media-toolbar').length;
      const tr = top?.getBoundingClientRect();
      const cr = canvas?.getBoundingClientRect();
      resolve({
        topHeight: tr?.height || 0,
        close: !!close,
        legacy, legacyTools,
        mediaRatio: view && cr ? cr.height / window.innerHeight : 0,
      });
    }, 300);
  }, 250));
});
record('G4', focus.legacy === 0 && !focus.legacyTools && focus.close &&
  focus.topHeight <= 56 && focus.mediaRatio >= 0.7,
  `顶栏高=${focus.topHeight.toFixed(0)}px 关闭按钮=${focus.close} 旧独立层=${focus.legacy} ` +
  `旧工具条=${focus.legacyTools || 0} 画布占高=${(focus.mediaRatio * 100).toFixed(0)}%`);

/* G5: Esc 恢复并排布局后几何仍成立。 */
await page.keyboard.press('Escape');
await page.waitForTimeout(200);
const restored = await page.evaluate(() => {
  const host = document.getElementById('review-assets');
  const cards = [...host.querySelectorAll('.refcard')];
  return {clipped: cards.filter(c => c.scrollHeight > c.clientHeight + 2).length,
          viewerHidden: document.getElementById('r2v-media-viewer')?.hidden};
});
record('G5', restored.clipped === 0 && restored.viewerHidden,
  `恢复后裁切=${restored.clipped}，放大层关闭=${restored.viewerHidden}`);

await page.screenshot({path: path.join(outDir, 'geometry-review.png')});
await browser.close();
const summary = {total: results.length, passed: results.filter(r => r.ok).length,
  failed: results.filter(r => !r.ok).length, results};
fs.writeFileSync(path.join(outDir, 'geometry-results.json'), JSON.stringify(summary, null, 2), 'utf8');
console.log(`几何验收：${summary.passed}/${summary.total} 通过`);
if (summary.failed) process.exitCode = 1;
