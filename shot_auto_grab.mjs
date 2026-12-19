/**
 * 为返修项 2 补一张现场截图：连续导入后开启自动抓取，确认窗确实弹出。
 * 用法: node tests/shot_auto_grab.mjs <url> <输出目录>
 */
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';

const url = process.argv[2];
const outDir = process.argv[3] || 'evidence/t2v-grab';
if (!url) { console.error('用法: node tests/shot_auto_grab.mjs <url> <outDir>'); process.exit(2); }
fs.mkdirSync(outDir, { recursive: true });

const headerless = fs.readFileSync('tests/fixtures/t2v-含人标.txt', 'utf8')
  .replace(/^\uFEFF/, '').trimEnd();
const withHeader = fs.readFileSync('tests/samples/t2v_real_paste_header.tsv', 'utf8')
  .replace(/^\uFEFF/, '');

const MAP = {
  raw_id: 0, sample_id: 1, target: 2,
  v1_style: 3, v1_summary: 4, v1_dynamic: 5, v1_static: 6,
  v2_tone: 7, v2_scene: 8, v2_subject: 9, v2_element: 10, v2_summary: 11, v2_instruction: 12,
  quality_opinion: 19,
};

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1500, height: 980 } });
await page.goto(url, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined');
await page.check('input[name="project-type"][value="t2v"]');

const open = () => page.evaluate(() => !document.getElementById('dialog-layer')?.hidden
  && !!document.getElementById('t2v-confirm-ok'));

// 先做两次有表头导入，制造「连续导入后」的状态
await page.fill('#paste', withHeader);
await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));
await page.evaluate(() => document.getElementById('grab')?.click());
await page.waitForTimeout(1500);

// 开启自动抓取
await page.evaluate(() => {
  const box = document.getElementById('auto-grab-box');
  box.checked = true;
  box.dispatchEvent(new Event('change', { bubbles: true }));
});
await page.waitForTimeout(300);

// 输入全新编号的无表头任务，等自动抓取弹窗
const fresh = headerless.replace(/SL0002/g, 'SL0008').replace(/DEMO_QA_0002/g, 'DEMO_QA_0008');
await page.fill('#paste', fresh);
await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));

let appeared = false;
for (let i = 0; i < 20; i++) {
  await page.waitForTimeout(400);
  if (await open()) { appeared = true; break; }
}
const state = await page.evaluate(() => ({
  tasks: tasks.length,
  checked: document.getElementById('auto-grab-box')?.checked === true,
  paste: document.getElementById('paste').value.length,
  progress: document.getElementById('progress')?.textContent?.trim() || '',
  columns: document.querySelectorAll('#dialog .mapping-col').length,
  fields: document.querySelectorAll('#dialog [data-field]').length,
}));
await page.screenshot({ path: path.join(outDir, 'G6-连续导入后自动抓取弹出确认窗.png') });
fs.writeFileSync(path.join(outDir, 'G6-截图说明.md'), [
  '# G6 现场截图说明', '',
  `- 截图文件：G6-连续导入后自动抓取弹出确认窗.png`,
  `- 复现步骤：先做有表头导入 → 开启自动抓取 → 输入全新编号的无表头机标+人标任务`,
  `- 8 秒内弹窗：${appeared}`,
  `- 任务数：${state.tasks}（弹窗确认前不建任务）`,
  `- 自动抓取复选框：${state.checked}`,
  `- 输入保留：${state.paste} 字`,
  `- 确认面板：${state.columns} 列 / ${state.fields} 个字段下拉`,
  '',
  '截图里应同时看到：确认面板打开、复选框勾选、输入框内容仍在。',
].join('\n'), 'utf8');

console.log('弹窗出现:', appeared, '| 状态:', state);
await browser.close();
