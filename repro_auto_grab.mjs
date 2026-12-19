/**
 * 复现复核意见「返修项 2」：连续导入 4 次后再开自动抓取，新任务是否进入确认弹窗。
 *
 * 用法: node tests/repro_auto_grab.mjs <url> [无表头样本] [有表头样本]
 * 只做观测，不写证据。
 */
import { chromium } from 'playwright';
import fs from 'fs';

const url = process.argv[2];
const headerlessFixture = process.argv[3] || 'tests/fixtures/t2v-含人标.txt';
const headerFixture = process.argv[4] || 'tests/samples/t2v_real_paste_header.tsv';
if (!url) { console.error('用法: node tests/repro_auto_grab.mjs <url>'); process.exit(2); }

const headerless = fs.readFileSync(headerlessFixture, 'utf8').replace(/^\uFEFF/, '').trimEnd();
const headerRaw = fs.readFileSync(headerFixture, 'utf8').replace(/^\uFEFF/, '').trimEnd();
const headerLines = headerRaw.split('\n');
const headerOnly = headerLines[0];                 // 表头
const headerOne = [headerOnly, headerLines[1]].join('\n');            // 表头 + 只有机标
const headerBoth = [headerOnly, headerLines[1], headerLines[2]].join('\n'); // 表头 + 两行

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage();
await page.goto(url, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined');
await page.check('input[name="project-type"][value="t2v"]');

/* 探针：记录 pause / resume 调用，以及 dialog 开关 */
await page.evaluate(() => {
  window.__log = [];
  for (const name of ['r2vPauseAuto', 'r2vResumeAuto']) {
    const fn = window[name];
    if (typeof fn === 'function') {
      window[name] = (...a) => { window.__log.push({ t: Date.now(), name }); return fn(...a); };
    }
  }
  const openDialog = window.showDialog;
  if (typeof openDialog === 'function') {
    window.showDialog = (...a) => { window.__log.push({ t: Date.now(), name: 'showDialog' }); return openDialog(...a); };
  }
  const hideDialog = window.hideDialog;
  if (typeof hideDialog === 'function') {
    window.hideDialog = (...a) => { window.__log.push({ t: Date.now(), name: 'hideDialog' }); return hideDialog(...a); };
  }
});

const panelOpen = () => page.evaluate(() =>
  !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'));
const state = () => page.evaluate(() => ({
  tasks: tasks.length,
  pasteLen: document.getElementById('paste').value.length,
  progress: document.getElementById('progress')?.textContent || '',
  checked: !!document.getElementById('auto-grab-box')?.checked,
  panel: !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'),
  ingesting: document.getElementById('grab')?.disabled === true,
}));

async function put(text, autoSubmit = true) {
  await page.fill('#paste', text);
  await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));
  if (autoSubmit && !(await page.isChecked('#auto-grab-box'))) {
    // 真实用户点「立即抓取」；headless 下按钮可能被滚动容器遮挡，用 DOM click 等价触发
    await page.evaluate(() => document.getElementById('grab').click());
  }
}

/* 无表头样本 20 列的字段映射（与 acceptance_t2v_confirm 一致） */
const MAP = {
  raw_id: 0, sample_id: 1, target: 2,
  v1_style: 3, v1_summary: 4, v1_dynamic: 5, v1_static: 6,
  v2_tone: 7, v2_scene: 8, v2_subject: 9, v2_element: 10, v2_summary: 11, v2_instruction: 12,
  quality_opinion: 19,
};

async function fillColumns(map) {
  for (const [field, index] of Object.entries(map)) {
    const exists = await page.$(`#dialog [data-field="${field}"]`);
    if (exists) await page.selectOption(`#dialog [data-field="${field}"]`, String(index));
  }
}

async function confirmIfOpen(tag, selectColumns = false) {
  await page.waitForTimeout(1200);
  let open = await panelOpen();
  const first = open;
  if (open && selectColumns) await fillColumns(MAP);
  let clicks = 0;
  while (open && clicks < 3) {
    await page.evaluate(() => document.getElementById('t2v-confirm-ok')?.click());
    clicks += 1;
    await page.waitForTimeout(1800);
    open = await panelOpen();
  }
  const error = await page.evaluate(() => document.getElementById('t2v-confirm-error')?.textContent || '');
  console.log(`  [${tag}] 首次弹窗=${first} 点击=${clicks} 仍开=${open} 错误="${error}"`);
  console.log('    →', await state());
}

console.log('初始:', await state());

/* 前置：确保自动抓取处于关闭，模拟复核的「先导入 4 次，再开启」 */
if (await page.isChecked('#auto-grab-box')) {
  await page.uncheck('#auto-grab-box');
  await page.waitForTimeout(300);
}
console.log('关闭自动抓取后:', await state());

/* 1) 有表头 · 只有机标 */
console.log('\n步骤 1 有表头·只有机标');
await put(headerOne); await confirmIfOpen('表头·仅机标');
/* 2) 有表头 · 机标+人标 */
console.log('步骤 2 有表头·机标+人标');
await put(headerBoth); await confirmIfOpen('表头·机标+人标');
/* 3) 无表头 · 只有机标 */
console.log('步骤 3 无表头·只有机标');
await put(headerless); await confirmIfOpen('无表头·仅机标', true);
/* 4) 无表头 · 机标+人标（新编号避免重复） */
console.log('步骤 4 无表头·机标+人标（新编号）');
const fresh = headerless.replace(/SL0002/g, 'SL0004').replace(/DEMO_QA_0002/g, 'DEMO_QA_0004');
await put(fresh); await confirmIfOpen('无表头·机标+人标', true);

const beforeAuto = await state();
console.log('\n4 次导入后:', beforeAuto);

/* 5) 开启自动抓取 */
await page.evaluate(() => { const box = document.getElementById('auto-grab-box'); box.checked = true; box.dispatchEvent(new Event('change', { bubbles: true })); });
await page.waitForTimeout(300);
console.log('开启自动抓取后:', await state());

/* 6) 输入全新编号的无表头任务，等 8 秒看是否弹确认窗 */
const next = headerless.replace(/SL0002/g, 'SL0003').replace(/DEMO_QA_0002/g, 'DEMO_CANCEL_0003');
const tasksBefore = (await state()).tasks;
await put(next);
let appeared = false;
for (let i = 0; i < 16; i++) {
  await page.waitForTimeout(500);
  if (await panelOpen()) { appeared = true; console.log(`  第 ${(i + 1) * 500}ms 出现确认弹窗`); break; }
}
const after = await state();
const ingest = await page.evaluate(() => {
  const box = document.getElementById('paste');
  return { value: box?.value?.length || 0 };
});
console.log('\n=== 复现结果 ===');
console.log('8 秒内出现弹窗:', appeared);
console.log('状态:', after);
console.log('任务数变化:', tasksBefore, '→', after.tasks, '| 输入保留:', ingest.value, '字');
const log = await page.evaluate(() => window.__log || []);
console.log('调用序列:', log.map(x => x.name.replace('r2v', '')).join(' → '));
const tail = log.slice(-8);
console.log('最后 8 次:', tail.map(x => x.name.replace('r2v', '')).join(' → '));

await browser.close();
