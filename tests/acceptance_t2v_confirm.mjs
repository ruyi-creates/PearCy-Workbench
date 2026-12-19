/* 无表头 T2V 逐列确认真实页面验收（复核 T2V-01D）。
 *
 * 口径：
 *   1) 无表头不能猜列：面板只给列事实（填写数/链接数/内容预览），所有字段默认「不使用」；
 *   2) 取消不得建任务、不得下载、输入原样保留；
 *   3) 错选（视频列选到无链接列）、重复映射必须被拦住，且不能生成错任务；
 *   4) 正确确认后才 ingest，落库字段必须与"有表头解析"一致（4 v1 / 6 v2 / 质检意见）。
 */
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';

const url = process.argv[2];
const outDir = process.argv[3] || 'evidence/t2v-confirm';
const ledgerPath = process.argv[4] || 'tests/t2v-confirm-actions.json';
const fixture = process.argv[5] || 'tests/fixtures/t2v-含人标.txt';
if (!url) {
  console.error('用法: node tests/acceptance_t2v_confirm.mjs <url> [outDir] [ledger] [fixture]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });
if (fs.existsSync(ledgerPath)) fs.rmSync(ledgerPath);

/* 无表头样本：直接取 fixture 的唯一数据行（不带表头）。 */
const headerless = fs.readFileSync(fixture, 'utf8').replace(/^\uFEFF/, '').trimEnd();

const results = [];
const shots = [];
const errors = [];
const record = (id, title, ok, detail) => {
  results.push({ id, title, ok: !!ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'} ${id} ${title} — ${detail}`);
};
const shot = async (page, name) => {
  await page.screenshot({ path: path.join(outDir, name), fullPage: false });
  shots.push(name);
};
const ledger = () => {
  if (!fs.existsSync(ledgerPath)) return [];
  try { return JSON.parse(fs.readFileSync(ledgerPath, 'utf8')); } catch { return []; }
};

const MAP = {
  raw_id: 0, sample_id: 1, target: 2,
  v1_style: 3, v1_summary: 4, v1_dynamic: 5, v1_static: 6,
  v2_tone: 7, v2_scene: 8, v2_subject: 9, v2_element: 10, v2_summary: 11, v2_instruction: 12,
  quality_opinion: 19,
};

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
page.on('pageerror', e => errors.push(String(e)));
page.on('response', res => { if (res.status() >= 400) errors.push(`HTTP ${res.status()} ${res.url()}`); });

const dialogOpen = () => page.evaluate(() => !document.getElementById('dialog-layer')?.hidden &&
  !!document.getElementById('t2v-confirm-ok'));

await page.goto(url, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined', null, { timeout: 15000 });
/* 项目类型由人选择，工具不猜：无表头没有任何列名证据，不能自动判成 T2V。
   因此先显式选「T2V 项目」，再走逐列确认。 */
await page.check('input[name="project-type"][value="t2v"]');
const initial = await page.evaluate(() => ({ tasks: tasks.length, projectType: window.projectType,
  page: document.getElementById('review').hidden ? 'home' : 'review' }));

/* 提交无表头输入：应当先弹确认面板，而不是直接建任务。 */
async function submitHeaderless() {
  await page.fill('#paste', headerless);
  await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));
  await page.click('#grab');
  await page.waitForTimeout(900);
}

await submitHeaderless();
const gate = await page.evaluate(() => ({
  tasks: tasks.length,
  open: !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'),
  columns: document.querySelectorAll('#dialog .mapping-col').length,
  fields: document.querySelectorAll('#dialog [data-field]').length,
  chosen: [...document.querySelectorAll('#dialog [data-field]')].map(s => s.value).filter(Boolean),
  linkCol: [...document.querySelectorAll('#dialog .mapping-col')][2]?.textContent?.replace(/\s+/g, ' ').trim().slice(0, 40),
  emptyCol: [...document.querySelectorAll('#dialog .mapping-col')][20]?.textContent?.replace(/\s+/g, ' ').trim().slice(0, 30),
}));
await shot(page, '01-无表头-逐列确认面板.png');
record('C0', '无表头先弹逐列确认，不直接建任务',
  initial.projectType === 't2v' && gate.open && gate.tasks === initial.tasks && gate.columns >= 14 && gate.fields === 14 &&
  gate.chosen.length === 0,
  `项目类型=${initial.projectType} 任务数=${gate.tasks}(初始 ${initial.tasks}) 面板=${gate.open} 列=${gate.columns} 字段=${gate.fields} 预选列=${gate.chosen.length}`);

/* 取消：不建任务、输入保留。 */
await page.click('#t2v-confirm-cancel');
await page.waitForTimeout(300);
const cancelled = await page.evaluate(() => ({
  tasks: tasks.length,
  open: !document.getElementById('dialog-layer')?.hidden,
  paste: document.getElementById('paste').value.length,
}));
record('C1', '取消后不建任务且输入原样保留',
  cancelled.tasks === initial.tasks && cancelled.open === false &&
  cancelled.paste === headerless.length,
  `任务数=${cancelled.tasks} 面板关闭=${!cancelled.open} 输入长度=${cancelled.paste}/${headerless.length}`);

/* 错选：把「视频地址」指到没有链接的 v1 列（第 4 列）。 */
await submitHeaderless();
await page.selectOption('#dialog [data-field="target"]', '3');
await page.selectOption('#dialog [data-field="sample_id"]', '1');
await page.selectOption('#dialog [data-field="v1_style"]', '4');
await page.click('#t2v-confirm-ok');
await page.waitForTimeout(400);
const wrongTarget = await page.evaluate(() => ({
  error: document.getElementById('t2v-confirm-error')?.textContent?.trim() || '',
  open: !!document.getElementById('t2v-confirm-ok'),
  tasks: tasks.length,
}));
await shot(page, '02-错选视频列-被拦下.png');
record('C2', '视频列选到无链接列被明确拦下',
  /链接/.test(wrongTarget.error) && wrongTarget.open && wrongTarget.tasks === initial.tasks,
  `提示="${wrongTarget.error}" 面板仍在=${wrongTarget.open} 任务数=${wrongTarget.tasks}`);

/* 重复映射：同一列既当 ID 又当 v1。 */
await page.selectOption('#dialog [data-field="target"]', '2');
await page.selectOption('#dialog [data-field="sample_id"]', '4');
await page.selectOption('#dialog [data-field="v1_summary"]', '4');
await page.click('#t2v-confirm-ok');
await page.waitForTimeout(400);
const dup = await page.evaluate(() => ({
  error: document.getElementById('t2v-confirm-error')?.textContent?.trim() || '',
  tasks: tasks.length,
}));
record('C3', '一个列被指定给两个字段时被拦下',
  /同时指定|只能对应一个字段/.test(dup.error) && dup.tasks === initial.tasks,
  `提示="${dup.error}" 任务数=${dup.tasks}`);

/* 正确确认：按真实列位逐项指定后导入。 */
for (const [field, index] of Object.entries(MAP)) {
  await page.selectOption(`#dialog [data-field="${field}"]`, String(index));
}
await shot(page, '03-逐列填写完成.png');
const ingestBefore = ledger().filter(e => e.action === 'ingest').length;
await page.click('#t2v-confirm-ok');
await page.waitForTimeout(1600);
const created = await page.evaluate(() => {
  const t = tasks.at(-1);
  return {
    tasks: tasks.length,
    sample: t?.sample,
    mode: t?.t2v_work_mode,
    v1: Object.values(t?.t2v_v1_fields || {}).filter(v => String(v).trim()).length,
    v2: Object.values(t?.t2v_v2_fields || {}).filter(v => String(v).trim()).length,
    opinion: (t?.t2v_quality_opinion || '').slice(0, 24),
    role: t?.assets?.[0]?.role,
    dialogOpen: !document.getElementById('dialog-layer').hidden,
  };
});
const ingest = ledger().filter(e => e.action === 'ingest');
/* 相对断言：同一环境下可重复运行，不依赖"这一轮是第几次导入"。 */
const landed = ingest.length === ingestBefore + 1 && ingest.at(-1).ok === true;
await shot(page, '04-确认后建任务.png');
record('C4', '确认映射后按真实字段建任务',
  created.tasks === initial.tasks + 1 && created.sample === 'SL0002' && created.v1 === 4 &&
  created.v2 === 6 && /^target/.test(created.role || '') && created.opinion.length >= 10 &&
  landed && created.dialogOpen === false,
  `任务数=${created.tasks} 样本=${created.sample} 模式=${created.mode} v1=${created.v1} v2=${created.v2} ` +
  `意见="${created.opinion}" 首素材=${created.role} 后端收到 ingest=${landed}`);

/* 后端收到的映射必须就是用户选的那份，且不含任何自动猜的额外列。 */
const sent = ingest.at(-1)?.columns || {};
const sentKeys = Object.keys(sent).sort();
const mapKeys = Object.keys(MAP).sort();
record('C5', '提交的列映射与用户选择完全一致（无自动补列）',
  JSON.stringify(sentKeys) === JSON.stringify(mapKeys) &&
  mapKeys.every(k => sent[k] === MAP[k]),
  `提交字段数=${sentKeys.length} 期望=${mapKeys.length} 一致=${mapKeys.every(k => sent[k] === MAP[k])}`);

const summary = {
  total: results.length,
  passed: results.filter(r => r.ok).length,
  failed: results.filter(r => !r.ok).length,
  browserErrors: errors,
  screenshots: shots,
  backendActions: ledger().filter(e => /^(t2v_columns|ingest)$/.test(e.action))
    .map(e => ({ action: e.action, kind: e.kind || null, columns: e.columns || null,
      fields: e.fields || null, ok: e.ok, error: e.error || null,
      sample: e.sample || null, mode: e.mode || null, v1: e.v1 ?? null, v2: e.v2 ?? null })),
  results,
};
fs.writeFileSync(path.join(outDir, 't2v-confirm-results.json'), JSON.stringify(summary, null, 2), 'utf8');
fs.writeFileSync(path.join(outDir, 't2v-confirm-results.md'),
  ['# 无表头 T2V 逐列确认证据（T2V-01D）', '',
   `- 结果：${summary.passed}/${summary.total} PASS，浏览器错误 ${errors.length} 条`,
   `- 截图：${shots.join('、')}`, '',
   '| 编号 | 项目 | 结果 | 明细 |', '|---|---|---|---|',
   ...results.map(r => `| ${r.id} | ${r.title} | ${r.ok ? 'PASS' : 'FAIL'} | ${r.detail} |`),
   '', '后端收到的动作：', '',
   '```json', JSON.stringify(summary.backendActions, null, 1), '```', '',
   '说明：列信息与解析均走生产代码（ReviewMixin._t2v_columns / parser.parse_table_text），',
   '验收环境只替代窗口层；WKWebView 内仍需人工确认一次。',
  ].join('\n'), 'utf8');

console.log(`\n${summary.passed}/${summary.total} PASS, errors=${errors.length}`);
await browser.close();
process.exit(summary.failed || errors.length ? 1 : 0);
