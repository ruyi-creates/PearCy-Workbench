/* 底稿初始化验收（复核方案 §3）
   规则：标注员在机标稿上修改，质检在标注稿上修改。
   W 组用真实页面、真实按钮与真实保存动作验证四条规定：
     1 只有机标稿时，标注工作稿显示完整机标内容；
     2 标注改并保存后，质检工作稿显示的是改后的标注稿；
     3 质检修改不反向污染机标与标注；
     4 重载后各自内容与颜色仍正确。
   断言读的是页面六栏真实文本与后端实际收到的 save_sections，不是面板高亮。 */
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';

const url = process.argv[2];
const outDir = process.argv[3] || 'evidence/workcopy';
const ledgerPath = process.argv[4] || 'evidence/workcopy/actions.json';
if (!url) {
  console.error('用法: node tests/acceptance_workcopy.mjs <url> [输出目录] [动作台账]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });

const records = [];
const errors = [];
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.on('pageerror', error => errors.push(String(error)));
page.on('console', msg => { if (msg.type() === 'error') errors.push(msg.text()); });

function record(id, name, passed, detail) {
  records.push({ id, name, passed: !!passed, detail });
  console.log(`${passed ? 'PASS' : 'FAIL'} ${id} ${name} — ${detail}`);
}
function ledger() {
  try { return JSON.parse(fs.readFileSync(ledgerPath, 'utf8')); } catch (_) { return []; }
}
async function shot(name) {
  await page.screenshot({ path: path.join(outDir, name), fullPage: false });
}
/* 读页面六栏的真实文本（不是 task 对象，避免读到内存里的回退值）。 */
async function columns() {
  return page.evaluate(() => {
    const areas = [...document.querySelectorAll('#sections-doc .sec-input[data-sec]')];
    const values = {};
    const runs = {};
    for (const area of areas) {
      values[area.dataset.sec] = area.textContent || '';
      runs[area.dataset.sec] = (window.R2VRichText?.read?.(area)?.runs || [])
        .map(run => ({ text: run.text, color: run.color }));
    }
    return { values, runs, docMode: window.r2vDocMode?.() };
  });
}
async function setColumn(name, text, color) {
  return page.evaluate(({ name, text, color }) => {
    const area = [...document.querySelectorAll('#sections-doc .sec-input[data-sec]')]
      .find(node => node.dataset.sec === name);
    if (!area) return false;
    window.R2VRichText.write(area, text, [{ text, color }]);
    area.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  }, { name, text, color });
}

await page.goto(url, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined' && tasks.length, null, { timeout: 15000 });
await page.evaluate(() => setPage('review'));
await page.waitForTimeout(600);
// 切到「六章型 · 仅机标」：机标是六章原文，标注工作稿应当从它深拷贝。
await page.evaluate(() => {
  const t = tasks.find(x => /六章型/.test(x.row || '')) || tasks[0];
  return changeTask(t.id);
});
await page.waitForTimeout(1200);

const machine = await page.evaluate(() => {
  const t = task();
  return {
    row: t.row,
    project: t.project,
    markC: !!t.mark_c_sections && Object.values(t.mark_c_sections || {}).some(v => String(v || '').trim()),
    machineSections: t.machine_sections || {},
    savedFlag: t.sections_saved,
  };
});

/* W1：标注工作稿（默认态）应显示完整机标内容，而不是空槽位。 */
const initial = await columns();
const machineNames = Object.keys(machine.machineSections || {}).filter(name =>
  String(machine.machineSections[name] || '').trim());
const matchMachine = machineNames.length > 0 && machineNames.every(name =>
  (initial.values[name] || '').trim() === String(machine.machineSections[name]).trim());
record('W1', '只有机标稿时，标注工作稿显示完整机标内容',
  initial.docMode === 'sections' && matchMachine,
  `题目=${machine.row} docMode=${initial.docMode} 机标栏数=${machineNames.length} ` +
  `逐栏一致=${matchMachine} 首栏="${String(initial.values[machineNames[0]] || '').slice(0, 18)}…"`);
await shot('W1-仅机标-标注工作稿.png');

/* W2：补齐动作必须真的到后端（alternate=false 的 save_sections）。 */
const savedForFirst = ledger().filter(entry =>
  entry.action === 'save_sections' && entry.alternate === false &&
  entry.keys && entry.keys.length >= 6);
record('W2', '标注工作稿缺失时已按机标补齐并落盘',
  savedForFirst.length > 0 && savedForFirst.every(entry => entry.task_found !== false),
  `alternate=false 的 save_sections 次数=${savedForFirst.length} ` +
  `最近摘要=${savedForFirst.at(-1)?.digest || '-'}`);

/* W3：改标注稿一栏并等自动保存。 */
const ANNOTATE_TEXT = '标注修改·基调·' + Date.now().toString().slice(-6);
await setColumn('基调', ANNOTATE_TEXT, 'red');
await page.waitForTimeout(900);
const afterEdit = await page.evaluate(() => {
  const t = task();
  return {
    dom: [...document.querySelectorAll('#sections-doc .sec-input[data-sec]')]
      .find(n => n.dataset.sec === '基调')?.textContent || '',
    saved: (t.sections || {})['基调'] || '',
    dirty: !!window.__dirtyProbe,
  };
});
record('W3', '标注稿修改已写入任务并保存',
  afterEdit.saved === ANNOTATE_TEXT,
  `页面="${afterEdit.dom.slice(0, 20)}" 任务字段="${String(afterEdit.saved).slice(0, 20)}"`);

/* W4：切到质检工作稿，必须是「改后的标注稿」，不是机标。 */
const beforeQuality = ledger().flatMap(entry => entry.action === 'save_sections' ? [entry] : []).length;
await page.evaluate(() => {
  const button = document.querySelector('#t2v-workmode [data-wm="quality"]');
  if (button) button.click();
});
await page.waitForTimeout(1400);
const quality = await columns();
record('W4', '切到质检工作稿后显示改后的标注稿（不是机标、不是空）',
  quality.docMode === 'markc' && (quality.values['基调'] || '') === ANNOTATE_TEXT &&
  (quality.values['基调'] || '') !== String(machine.machineSections['基调'] || ''),
  `docMode=${quality.docMode} 质检首栏="${String(quality.values['基调'] || '').slice(0, 22)}"`);
const afterQuality = ledger().filter(entry => entry.action === 'save_sections');
record('W5', '质检工作稿缺失时按当前标注稿补齐（alternate 侧落盘）',
  afterQuality.length > beforeQuality &&
  afterQuality.slice(beforeQuality).some(entry => entry.alternate === true),
  `切换后新增 save_sections=${afterQuality.length - beforeQuality} ` +
  `其中 alternate=true ${afterQuality.slice(beforeQuality).filter(e => e.alternate === true).length} 次`);
await shot('W2-切到质检工作稿.png');

/* W6：改质检稿一栏，不能污染机标与标注。 */
const QUALITY_TEXT = '质检修改·基调·' + Date.now().toString().slice(-6);
await setColumn('基调', QUALITY_TEXT, 'blue');
await page.waitForTimeout(900);
const isolation = await page.evaluate(() => {
  const t = task();
  return {
    machine: String((t.machine_sections || {})['基调'] || ''),
    annotated: String((t.sections || {})['基调'] || ''),
    quality: String((t.alternate_sections || {})['基调'] || ''),
    docMode: window.r2vDocMode?.(),
  };
});
record('W6', '质检修改不回写机标与标注稿',
  isolation.quality === QUALITY_TEXT && isolation.annotated === ANNOTATE_TEXT &&
  isolation.machine !== QUALITY_TEXT && isolation.machine !== ANNOTATE_TEXT,
  `机标="${isolation.machine.slice(0, 14)}" 标注="${isolation.annotated.slice(0, 18)}" ` +
  `质检="${isolation.quality.slice(0, 18)}"`);

/* W7：切回标注稿，必须仍是我改的标注值，不是质检值。 */
await page.evaluate(() => {
  const button = document.querySelector('#t2v-workmode [data-wm="annotate"]');
  if (button) button.click();
});
await page.waitForTimeout(1300);
const backAnnotate = await columns();
record('W7', '切回标注工作稿仍是标注值（两稿不串）',
  backAnnotate.docMode === 'sections' && (backAnnotate.values['基调'] || '') === ANNOTATE_TEXT,
  `docMode=${backAnnotate.docMode} 首栏="${String(backAnnotate.values['基调'] || '').slice(0, 22)}"`);

/* W8：重载（模拟重开任务）后两稿与颜色仍分别正确。 */
await page.evaluate(() => reload());
await page.waitForTimeout(1500);
await page.evaluate(() => setPage('review'));
await page.waitForTimeout(500);
const reloadedAnnotate = await columns();
const annotateColor = (reloadedAnnotate.runs['基调'] || []).find(run => run.text === ANNOTATE_TEXT)?.color;
await page.evaluate(() => {
  const button = document.querySelector('#t2v-workmode [data-wm="quality"]');
  if (button) button.click();
});
await page.waitForTimeout(1300);
const reloadedQuality = await columns();
const qualityColor = (reloadedQuality.runs['基调'] || []).find(run => run.text === QUALITY_TEXT)?.color;
record('W8', '重载后标注稿与质检稿内容、颜色分别正确',
  (reloadedAnnotate.values['基调'] || '') === ANNOTATE_TEXT &&
  (reloadedQuality.values['基调'] || '') === QUALITY_TEXT &&
  annotateColor === 'red' && qualityColor === 'blue',
  `标注="${String(reloadedAnnotate.values['基调'] || '').slice(0, 18)}" 色=${annotateColor}；` +
  `质检="${String(reloadedQuality.values['基调'] || '').slice(0, 18)}" 色=${qualityColor}`);
await shot('W3-重载后两稿分存.png');

/* W9：第二题（机标+人标，默认质检态）不能被底稿逻辑覆盖已有内容。 */
const beforeSecond = ledger().length;
await page.evaluate(() => {
  const t = tasks.find(x => /机标\+人标/.test(x.row || '')) || tasks[1];
  return changeTask(t.id);
});
await page.waitForTimeout(1200);
const second = await page.evaluate(() => {
  const t = task();
  return {
    row: t.row,
    docMode: window.r2vDocMode?.(),
    quality: String((t.alternate_sections || {})['基调'] || ''),
  };
});
record('W9', '已有工作稿不被初始化逻辑覆盖（第二题保持原值）',
  second.quality === '既有质检稿·基调',
  `题目=${second.row} docMode=${second.docMode} 质检首栏="${second.quality.slice(0, 20)}" ` +
  `（期望 既有质检稿·基调） 新增写盘=${ledger().length - beforeSecond} 次`);

/* W10：语义表题目（机标=v1 四列）六栏必须留空，不能用 v1 去填 v2。
   这一条用来锁死「不按文本数量硬猜列/硬填字段」。 */
await page.evaluate(() => {
  const t = tasks.find(x => /语义表/.test(x.row || '')) || tasks[0];
  return changeTask(t.id);
});
await page.waitForTimeout(1100);
const semantic = await page.evaluate(() => {
  const t = task();
  const values = {};
  for (const area of document.querySelectorAll('#sections-doc .sec-input[data-sec]')) {
    values[area.dataset.sec] = area.textContent || '';
  }
  const v1 = t.t2v_v1_fields || {};
  const filled = Object.values(values).filter(v => String(v || '').trim()).length;
  return { filled, docMode: window.r2vDocMode?.(), v1Filled: Object.values(v1).filter(v => String(v || '').trim()).length };
});
record('W10', '语义表题目不把 v1 内容灌进 v2 六栏（空是正确状态）',
  semantic.filled === 0 && semantic.v1Filled > 0,
  `v1 有值字段=${semantic.v1Filled} 六栏已填=${semantic.filled} docMode=${semantic.docMode}`);

const passed = records.filter(r => r.passed).length;
const summary = {
  generated_at: new Date().toISOString(), url, passed, total: records.length,
  browserErrors: errors, records,
};
fs.writeFileSync(path.join(outDir, 'workcopy-results.json'), JSON.stringify(summary, null, 2));
fs.writeFileSync(path.join(outDir, 'workcopy-results.md'), [
  '# 底稿初始化验收结果（标注←机标 / 质检←标注）',
  '',
  `- 生成时间：${summary.generated_at}`,
  `- 通过：${passed} / ${records.length}`,
  `- 浏览器错误：${errors.length}`,
  '',
  '| 编号 | 断言 | 结果 | 实测 |',
  '|---|---|---|---|',
  ...records.map(r => `| ${r.id} | ${r.name} | ${r.passed ? 'PASS' : 'FAIL'} | ${r.detail} |`),
  '',
].join('\n'), 'utf8');

await browser.close();
console.log(`\n通过 ${passed}/${records.length}，浏览器错误 ${errors.length}`);
if (errors.length) console.log(errors.slice(0, 5).join('\n'));
process.exit(passed === records.length && errors.length === 0 ? 0 : 1);
