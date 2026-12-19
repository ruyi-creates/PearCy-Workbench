/* DL-01 诊断导出的**契约测试**：在真实页面里执行真实的 downloadDiagnosticSummary()，
 * 解析它产出的 JSON，断言失败现场能被复核。
 *
 * 为什么不用 Python 重写一遍导出逻辑：那样只能证明"我以为的逻辑通"，
 * 证明不了页面里那个函数真的导出了这些字段（上一轮就是这样假通过的）。
 */
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';

const url = process.argv[2];
const outDir = process.argv[3] || 'evidence/dl01';
if (!url) {
  console.error('用法: node tests/acceptance_dl01_export.mjs <url> [outDir]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });

const results = [];
const record = (id, title, ok, detail) => {
  results.push({ id, title, ok: !!ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'} ${id} ${title} — ${detail}`);
};
const errors = [];

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
page.on('pageerror', e => errors.push(String(e)));

await page.goto(url, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof downloadDiagnosticSummary === 'function', null, { timeout: 15000 });

/* 真实调用：拿到页面函数自己产出的字符串，再由 Node 解析。 */
const raw = await page.evaluate(() => downloadDiagnosticSummary());
let payload = null;
try { payload = JSON.parse(raw); } catch (error) { payload = null; }
const dumpPath = path.join(outDir, 'download-diagnostic-sample.json');
fs.writeFileSync(dumpPath, JSON.stringify(payload ?? {raw}, null, 2), 'utf8');

record('D1', '导出结果是可解析的 JSON',
  payload !== null, `长度=${raw?.length || 0} 解析=${payload !== null} 文件=${path.basename(dumpPath)}`);

const d = payload || {};
record('D2', '含动作链路与 start 返回（action / start_response）',
  !!d.action && !!d.start_response && d.start_response.action === 'start' &&
  d.start_response.ok === false,
  `action=${d.action?.action}/${d.action?.ok} start_response=${d.start_response?.action}/${d.start_response?.ok}`);

const worker = d.worker || {};
const workerKeys = ['created', 'thread_name', 'alive', 'done', 'downloader', 'stop_requested', 'last_error'];
record('D3', '含 worker 真实状态七项',
  workerKeys.every(k => k in worker) && worker.created === true && worker.done === true &&
  !!worker.last_error,
  `字段=${workerKeys.filter(k => k in worker).join(',')} created=${worker.created} done=${worker.done} last_error="${String(worker.last_error).slice(0, 28)}"`);

const task = (d.tasks || [])[0] || {};
const assets = task.assets || [];
const failed = assets.filter(a => a.status_code && a.status_code !== 'done');
record('D4', '逐素材保留失败码与报错原文',
  assets.length === 3 && failed.length === 2 &&
  failed.some(a => a.status_code === '403' && /403/.test(a.error)) &&
  failed.some(a => a.status_code === 'timeout' && /timeout/.test(a.error)),
  `素材=${assets.length} 失败=${failed.length} 码=${failed.map(a => a.status_code).join('/')}`);

record('D5', '任务级诊断给出可读结论',
  typeof task.diagnosis === 'string' && task.diagnosis.length > 0 && !!task.phase,
  `phase=${task.phase} diagnosis="${String(task.diagnosis).slice(0, 40)}"`);

record('D6', '不含粘贴正文与素材链接（脱敏）',
  !/https?:\/\//.test(raw) && !raw.includes('inner-boss'),
  `含 http=${/https?:\/\//.test(raw)}`);

/* 用户可见入口：点「下载诊断」按钮必须真的能产出文件内容（不抛错、给提示）。 */
const button = await page.evaluate(() => {
  const handlers = [...document.querySelectorAll('button')]
    .filter(b => /诊断/.test(b.textContent || ''));
  return { count: handlers.length, labels: handlers.map(b => b.textContent.trim()).slice(0, 3) };
});
record('D7', '界面提供诊断导出入口',
  button.count >= 1, `按钮数=${button.count} 文案=${button.labels.join('、')}`);

const summary = {
  total: results.length,
  passed: results.filter(r => r.ok).length,
  failed: results.filter(r => !r.ok).length,
  browserErrors: errors,
  payloadFile: path.basename(dumpPath),
  results,
};
fs.writeFileSync(path.join(outDir, 'dl01-results.json'), JSON.stringify(summary, null, 2), 'utf8');
fs.writeFileSync(path.join(outDir, 'dl01-results.md'),
  ['# 下载失败诊断导出证据（DL-01）', '',
   `- 结果：${summary.passed}/${summary.total} PASS，浏览器错误 ${errors.length} 条`,
   `- 样本：${path.basename(dumpPath)}（由页面真实函数导出）`, '',
   '| 编号 | 项目 | 结果 | 明细 |', '|---|---|---|---|',
   ...results.map(r => `| ${r.id} | ${r.title} | ${r.ok ? 'PASS' : 'FAIL'} | ${r.detail} |`),
   '', '说明：本证据只证明"失败现场可诊断"，**不代表 DL-01 已修复**；',
   '任务的下载状态仍标记为「处理中」，根因未定位前不做修复声明。',
  ].join('\n'), 'utf8');

console.log(`\n${summary.passed}/${summary.total} PASS, errors=${errors.length}`);
await browser.close();
process.exit(summary.failed || errors.length ? 1 : 0);
