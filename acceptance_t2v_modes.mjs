/* T2V 工作模式界面证据：标注态 / 质检态 / 人工切换态。
 * 真实 review.html + 真实语义表样本（fixtures/t2v-含人标.txt），Chromium 截图。
 * 复核 DOC-01 后的验收口径：
 *   1) 面板高亮必须从真实 docMode 反推，不能自说自话；
 *   2) 人工切换必须真的换 docMode，且换之前先把当前工作稿发给后端；
 *   3) 质检意见必须真的发 save_quality_document，落到任务字段；
 *   4) 切题后按来源回到默认文稿，不残留上一题的人工选择。
 * 不冒充 WKWebView：仅证明界面接线、模式判定与落盘时序成立。
 */
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';

const url = process.argv[2];
const outDir = process.argv[3] || 'evidence/t2v-modes';
const ledgerPath = process.argv[4] || 'tests/t2v-actions.json';
if (!url) {
  console.error('用法: node tests/acceptance_t2v_modes.mjs <url> [outDir] [ledger.json]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });
if (fs.existsSync(ledgerPath)) fs.rmSync(ledgerPath);

const results = [];
const shots = [];
const errors = [];
const record = (id, title, ok, detail) => {
  results.push({ id, title, ok: !!ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'} ${id} ${title} — ${detail}`);
};
const shot = async (page, name) => {
  const file = path.join(outDir, name);
  await page.screenshot({ path: file, fullPage: false });
  shots.push(name);
  return name;
};
/* 后端实际收到的动作（不是前端自称）。 */
const ledger = () => {
  if (!fs.existsSync(ledgerPath)) return [];
  try { return JSON.parse(fs.readFileSync(ledgerPath, 'utf8')); } catch { return []; }
};

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
page.on('pageerror', e => errors.push(String(e)));
page.on('response', res => { if (res.status() >= 400) errors.push(`HTTP ${res.status()} ${res.url()}`); });

await page.goto(url, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined' && tasks.length >= 2, null, { timeout: 15000 });
await page.click('#switch');
await page.waitForTimeout(500);

/* T0 桌面：两题在列表里，模式标签由来源驱动。 */
const boot = await page.evaluate(() => {
  const panel = document.getElementById('t2v-workmode');
  return {
    taskCount: tasks.length,
    modes: tasks.map(t => ({ row: t.row, mode: t.t2v_work_mode,
      v1: Object.keys(t.t2v_v1_fields || {}).length,
      v2: Object.values(t.t2v_v2_fields || {}).filter(Boolean).length })),
    panelExists: !!panel,
    panelHidden: panel?.hidden,
  };
});
record('T0', 'T2V 语义样本载入并进入审核台',
  boot.taskCount >= 2 && boot.panelExists && boot.panelHidden === false,
  `题目=${boot.taskCount} 面板=${boot.panelExists} 隐藏=${boot.panelHidden} 来源=${JSON.stringify(boot.modes)}`);

/* 时序探针：记录前端发出的 save_* 与 docMode 变更先后，用于证明"先落盘再切"。 */
await page.evaluate(() => {
  window.__order = [];
  const api0 = window.api;
  window.api = function (action, data) {
    window.__order.push({ kind: 'api', action });
    return api0.call(this, action, data);
  };
  const set0 = window.setDocMode;
  window.setDocMode = function (mode) {
    window.__order.push({ kind: 'docMode', mode });
    return set0(mode);
  };
});

/* T1 标注态：只有 v1 → 默认标注工作稿，无质检意见框，v2 来源区块隐藏。 */
const annotate = await page.evaluate(() => {
  const panel = document.getElementById('t2v-workmode');
  const on = panel.querySelector('[data-wm].on');
  return {
    mode: on?.dataset.wm,
    docMode: window.r2vDocMode(),
    opinionHidden: panel.querySelector('#t2v-wm-opinion-label').hidden,
    v1Rows: panel.querySelectorAll('.t2v-wm-v1 .t2v-wm-source-row').length,
    v2Hidden: panel.querySelector('#t2v-v2-source').hidden,
    status: panel.querySelector('#t2v-wm-status')?.textContent?.trim(),
  };
});
await page.locator('#t2v-workmode').scrollIntoViewIfNeeded();
await shot(page, '01-标注态-仅机标.png');
record('T1', '仅机标默认进标注工作稿',
  annotate.mode === 'annotate' && annotate.docMode === 'sections' &&
  annotate.opinionHidden === true && annotate.v1Rows === 4 && annotate.v2Hidden === true,
  `模式=${annotate.mode} docMode=${annotate.docMode} 意见框隐藏=${annotate.opinionHidden} v1 行=${annotate.v1Rows} v2区块隐藏=${annotate.v2Hidden}`);

/* T2 人工切换：先改工作稿制造未保存内容，再点「质检工作稿」。
   断言：docMode 真的变成 markc、后端在切换之前收到 save_sections、来源不变。 */
const edited = await page.evaluate(() => {
  const area = document.querySelector('#sections-doc .sec-input[data-sec]');
  if (!area) return { edited: false };
  area.textContent = area.textContent + '（标注侧补充）';
  area.dispatchEvent(new Event('input', { bubbles: true }));
  return { edited: true, sec: area.dataset.sec, text: area.textContent.slice(-12) };
});
await page.click('#t2v-workmode [data-wm="quality"]');
await page.waitForTimeout(700);
const switched = await page.evaluate(() => {
  const panel = document.getElementById('t2v-workmode');
  const order = window.__order.map(step => step.kind === 'api' ? step.action : 'docMode:' + step.mode);
  return {
    mode: panel.querySelector('[data-wm].on')?.dataset.wm,
    docMode: window.r2vDocMode(),
    opinionHidden: panel.querySelector('#t2v-wm-opinion-label').hidden,
    v1Rows: panel.querySelectorAll('.t2v-wm-v1 .t2v-wm-source-row').length,
    status: panel.querySelector('#t2v-wm-status')?.textContent?.trim(),
    order,
  };
});
const saveIdx = switched.order.indexOf('save_sections');
const switchIdx = switched.order.indexOf('docMode:markc');
const savedBefore = saveIdx >= 0 && switchIdx > saveIdx;
const ledgerAfterSwitch = ledger();
const backendSaved = ledgerAfterSwitch.some(e => e.action === 'save_sections' && e.task);
await shot(page, '02-切换态-先落盘再改docMode.png');
record('T2', '人工切换标注→质检：先落盘、再改真实 docMode',
  switched.mode === 'quality' && switched.docMode === 'markc' &&
  switched.opinionHidden === false && switched.v1Rows === 4 &&
  edited.edited && savedBefore && backendSaved,
  `模式=${switched.mode} docMode=${switched.docMode} 意见框=${!switched.opinionHidden} ` +
  `落盘先于切换=${savedBefore}(${switched.order.join('→')}) 后端收到 save_sections=${backendSaved}`);

/* T3 质检态：切到第二题（机标+人标）默认质检，v2 六行只读来源。 */
await page.evaluate(() => changeTask(tasks.find(t => t.t2v_work_mode === 'quality').id));
await page.waitForTimeout(600);
const quality = await page.evaluate(() => {
  const panel = document.getElementById('t2v-workmode');
  const v2Rows = panel.querySelectorAll('.t2v-wm-v2 .t2v-wm-source-row');
  const filled = [...v2Rows].filter(r => !r.textContent.includes('（空）')).map(r => r.querySelector('b')?.textContent);
  return {
    mode: panel.querySelector('[data-wm].on')?.dataset.wm,
    docMode: window.r2vDocMode(),
    opinionHidden: panel.querySelector('#t2v-wm-opinion-label').hidden,
    opinion: panel.querySelector('#t2v-wm-opinion')?.value?.slice(0, 70) || '',
    v2Rows: v2Rows.length,
    v2Filled: filled,
    v2Hidden: panel.querySelector('#t2v-v2-source').hidden,
    sample: task()?.sample,
  };
});
await shot(page, '03-质检态-机标加人标.png');
record('T3', '机标+人标默认进质检工作稿',
  quality.mode === 'quality' && quality.docMode === 'markc' && quality.opinionHidden === false &&
  quality.v2Rows === 6 && quality.v2Filled.length === 6 && quality.v2Hidden === false,
  `样例=${quality.sample} 模式=${quality.mode} docMode=${quality.docMode} 意见="${quality.opinion}" v2 行=${quality.v2Rows} 非空=${quality.v2Filled.length}`);

/* T4 六栏工作稿可编辑：只改当前工作稿，不动机标原稿与 v1/v2 来源。 */
const edit = await page.evaluate(() => {
  const before = {
    machine: task().machine,
    v1: JSON.stringify(task().t2v_v1_fields),
    v2: JSON.stringify(task().t2v_v2_fields),
    markc: JSON.stringify(task().mark_c_sections),
  };
  const area = document.querySelector('#sections-doc .sec-input[data-sec]');
  const original = area ? area.textContent : '';
  if (area) {
    area.textContent = original + '（质检补充）';
    area.dispatchEvent(new Event('input', { bubbles: true }));
  }
  return {
    editable: !!area && area.contentEditable !== 'false',
    edited: area ? area.textContent.includes('（质检补充）') : false,
    sec: area?.dataset.sec || null,
    machineIntact: task().machine === before.machine,
    v1Intact: JSON.stringify(task().t2v_v1_fields) === before.v1,
    v2Intact: JSON.stringify(task().t2v_v2_fields) === before.v2,
    markcIntact: JSON.stringify(task().mark_c_sections) === before.markc,
  };
});
await shot(page, '04-质检工作稿编辑-来源不动.png');
record('T4', '工作稿可编辑且来源只读不被改写',
  edit.editable && edit.edited && edit.machineIntact && edit.v1Intact &&
  edit.v2Intact && edit.markcIntact,
  `可编辑=${edit.editable} 已改=${edit.edited} 机标未动=${edit.machineIntact} v1未动=${edit.v1Intact} v2未动=${edit.v2Intact} 标C未动=${edit.markcIntact}`);

/* T5 质检意见真的落到任务字段（后端收到 save_quality_document）。 */
const opinionText = '第 3 秒切镜过早，返修：需补主体镜头（界面验收探针）';
await page.fill('#t2v-wm-opinion', opinionText);
await page.waitForTimeout(1100);
const afterOpinion = await page.evaluate(() => ({
  status: document.getElementById('t2v-wm-status')?.textContent?.trim(),
  field: task()?.t2v_quality_opinion || '',
  value: document.getElementById('t2v-wm-opinion')?.value || '',
}));
const opinionLedger = ledger().filter(e => e.action === 'save_quality_document');
const opinionSaved = opinionLedger.some(e => (e.opinion_len || 0) >= opinionText.length - 4);
await shot(page, '05-质检意见保存.png');
record('T5', '质检意见写入任务字段（不再被 R2V 入口拒绝）',
  opinionSaved && afterOpinion.field.includes('切镜过早') && /已保存/.test(afterOpinion.status),
  `后端收到=${opinionSaved} 任务字段="${afterOpinion.field.slice(0, 24)}" 状态="${afterOpinion.status}"`);

/* T6 切题往返：回第一题必须回到其默认文稿（标注），不残留上一题的人工选择。 */
await page.evaluate(() => changeTask(tasks.find(t => t.t2v_work_mode === 'annotate').id));
await page.waitForTimeout(450);
const back = await page.evaluate(() => ({
  mode: document.querySelector('#t2v-workmode [data-wm].on')?.dataset.wm,
  docMode: window.r2vDocMode(),
  opinionHidden: document.getElementById('t2v-wm-opinion-label').hidden,
  row: task()?.row,
}));
await shot(page, '06-切回标注题-回到默认文稿.png');
record('T6', '切题后按来源回到默认文稿，不残留人工选择',
  back.mode === 'annotate' && back.docMode === 'sections' && back.opinionHidden === true,
  `题=${back.row} 模式=${back.mode} docMode=${back.docMode} 意见框隐藏=${back.opinionHidden}`);

/* T7 两稿分键：同一题先写主稿（标注侧），再切质检写备用稿，
   后端必须收到同一任务的两条 save_sections（alternate 一真一假）且内容不同。 */
await page.click('#t2v-workmode [data-wm="quality"]');
await page.waitForTimeout(500);
const altEdit = await page.evaluate(() => {
  const area = document.querySelector('#sections-doc .sec-input[data-sec]');
  if (!area) return { edited: false };
  area.textContent = (area.textContent || '') + '（质检侧另存）';
  area.dispatchEvent(new Event('input', { bubbles: true }));
  return { edited: true, docMode: window.r2vDocMode(), row: task()?.row };
});
await page.waitForTimeout(1000);
const slots = ledger().filter(e => e.action === 'save_sections');
const mainSaves = slots.filter(e => e.alternate === false);
const altSaves = slots.filter(e => e.alternate === true);
const sameTask = altSaves.some(a => mainSaves.some(m => m.task === a.task));
const digestsDiffer = altSaves.some(a => mainSaves.some(m => m.task === a.task && m.digest !== a.digest));
await shot(page, '07-质检侧另存-两稿分键.png');
record('T7', '主稿与备用稿分键保存，不互相覆盖',
  altEdit.edited && altEdit.docMode === 'markc' && mainSaves.length > 0 &&
  altSaves.length > 0 && sameTask && digestsDiffer,
  `另存已编辑=${altEdit.edited} 当前题=${altEdit.row} 主稿写入=${mainSaves.length} 备用稿写入=${altSaves.length} ` +
  `同一题两稿=${sameTask} 内容不同=${digestsDiffer}`);

const summary = {
  total: results.length,
  passed: results.filter(r => r.ok).length,
  failed: results.filter(r => !r.ok).length,
  browserErrors: errors,
  screenshots: shots,
  backendActions: ledger().filter(e => /^(save_sections|save_quality_document|t2v_columns|ingest)$/.test(e.action))
    .map(e => ({ action: e.action, task: e.task || null,
      alternate: e.alternate ?? null, keys: e.keys ? e.keys.length : null,
      digest: e.digest || null, opinion_len: e.opinion_len ?? null,
      kind: e.kind || null, ok: e.ok ?? true })),
  results,
};
fs.writeFileSync(path.join(outDir, 't2v-modes-results.json'),
  JSON.stringify(summary, null, 2), 'utf8');
fs.writeFileSync(path.join(outDir, 't2v-modes-results.md'),
  ['# T2V 工作模式界面证据（DOC-01 返修后）', '',
   `- 结果：${summary.passed}/${summary.total} PASS，浏览器错误 ${errors.length} 条`,
   `- 截图：${shots.join('、')}`, '',
   '| 编号 | 项目 | 结果 | 明细 |', '|---|---|---|---|',
   ...results.map(r => `| ${r.id} | ${r.title} | ${r.ok ? 'PASS' : 'FAIL'} | ${r.detail} |`),
   '', '后端实际收到的动作（时序证据）：', '',
   '| 动作 | 任务 | 备用稿 | 字段数 | 内容摘要 | 意见长度 |', '|---|---|---|---|---|---|',
   ...summary.backendActions.map(a => `| ${a.action} | ${a.task || '-'} | ${a.alternate ?? '-'} | ${a.keys ?? '-'} | ${a.digest || '-'} | ${a.opinion_len ?? '-'} |`),
   '', '说明：本证据来自真实 review.html + 真实语义表样本的 Chromium 渲染；',
   '保存接口在验收环境里由 tests/harness_t2v.py 承接（记录请求并回写任务字段），',
   '真实磁盘落盘由 tests/test_doc_mode_mapping.py 直接调用 _save_review_sections 证明；',
   'WKWebView 内的同项仍需人工确认。',
  ].join('\n'), 'utf8');

console.log(`\n${summary.passed}/${summary.total} PASS, errors=${errors.length}`);
await browser.close();
process.exit(summary.failed || errors.length ? 1 : 0);
