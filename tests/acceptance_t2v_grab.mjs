/* T2V 抓取改造方案 §七 B/C 真机验收（真实 review.html 入口）。
 *
 * 覆盖：
 *   G0 只选部分 v1 时明确列出缺哪些，再点一次才提交（不静默漏列）
 *   G1 后端校验失败回到同一弹窗，14 个选择全保留，改一列即可成功
 *   G2 自动抓取定时器在弹窗打开期间不重复提交
 *   G3 剪贴板 HTML → 通用 TSV：超链接保留真实 href、单元格多行正确转义
 *   G4 有表头直连：不弹确认窗，7 列标注行也能建任务（真机样本回归）
 *
 * harness 需带 R2V_FAIL_INGEST_ONCE=1 启动，以便 G1 复现一次后端失败。
 */
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';

const url = process.argv[2];
const outDir = process.argv[3] || 'evidence/t2v-grab';
const ledgerPath = process.argv[4] || 'evidence/t2v-grab/actions.json';
const headerlessFixture = process.argv[5] || 'tests/fixtures/t2v-含人标.txt';
const headerFixture = process.argv[6] || 'tests/samples/t2v_real_paste_header.tsv';
if (!url) {
  console.error('用法: node tests/acceptance_t2v_grab.mjs <url> [outDir] [ledger] [无表头样本] [有表头样本]');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });
if (fs.existsSync(ledgerPath)) fs.rmSync(ledgerPath);

const headerless = fs.readFileSync(headerlessFixture, 'utf8').replace(/^\uFEFF/, '').trimEnd();
const withHeader = fs.readFileSync(headerFixture, 'utf8').replace(/^\uFEFF/, '');

const results = [];
const errors = [];
const record = (id, title, ok, detail) => {
  results.push({ id, title, ok: !!ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'} ${id} ${title} — ${detail}`);
};
const ledger = () => {
  if (!fs.existsSync(ledgerPath)) return [];
  try { return JSON.parse(fs.readFileSync(ledgerPath, 'utf8')); } catch { return []; }
};
const ingestCount = () => ledger().filter(e => e.action === 'ingest').length;

const MAP = {
  raw_id: 0, sample_id: 1, target: 2,
  v1_style: 3, v1_summary: 4, v1_dynamic: 5, v1_static: 6,
  v2_tone: 7, v2_scene: 8, v2_subject: 9, v2_element: 10, v2_summary: 11, v2_instruction: 12,
  quality_opinion: 19,
};

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1500, height: 980 } });
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
page.on('pageerror', e => errors.push(String(e)));

await page.goto(url, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined', null, { timeout: 15000 });
await page.check('input[name="project-type"][value="t2v"]');
const baseTasks = await page.evaluate(() => tasks.length);

const dialogOpen = () => page.evaluate(() =>
  !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'));

async function pasteAndGrab(text) {
  await page.fill('#paste', text);
  await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));
  await page.click('#grab');
  await page.waitForTimeout(900);
}
async function pickAll(map) {
  for (const [field, index] of Object.entries(map)) {
    await page.selectOption(`#dialog [data-field="${field}"]`, String(index));
  }
}

async function resetPanel() {
  const open = await page.evaluate(() => !!document.getElementById('t2v-confirm-ok')
    && !document.getElementById('dialog-layer')?.hidden);
  if (open) {
    await page.evaluate(() => document.getElementById('t2v-confirm-cancel')?.click());
    await page.waitForTimeout(300);
  }
  // 项目类型是两个独立维度：G3 的 HTML 粘贴会按内容 detect 成 r2v，
  // 后续几项必须显式回到 T2V，否则测的就不是 T2V 确认链。
  await page.check('input[name="project-type"][value="t2v"]');
}

/* ---------- G2 自动抓取定时器不绕过弹窗 ---------- */
{
  await page.check('#auto-grab-box');
  await page.fill('#paste', headerless);
  await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));
  await page.waitForTimeout(2600);
  const state = await page.evaluate(() => ({
    open: !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'),
    tasks: tasks.length,
    paste: document.getElementById('paste').value.length,
  }));
  const ingests = ingestCount();
  record('G2', '自动抓取定时器不绕过确认弹窗重复提交',
    state.open && state.tasks === baseTasks && ingests === 0 && state.paste > 0,
    `面板=${state.open} 任务数=${state.tasks} ingest=${ingests} 输入保留=${state.paste} 字`);
  await page.click('#t2v-confirm-cancel');
  await page.waitForTimeout(200);
  await page.uncheck('#auto-grab-box');
}

/* ---------- G1 后端校验失败 → 回到同一弹窗，选择全保留 ---------- */
{
  await pasteAndGrab(headerless);
  await pickAll(MAP);
  const before = ingestCount();
  await page.click('#t2v-confirm-ok');
  await page.waitForTimeout(1500);
  const failed = await page.evaluate(() => ({
    open: !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'),
    error: document.getElementById('t2v-confirm-error')?.textContent?.trim() || '',
    kept: [...document.querySelectorAll('#dialog [data-field]')]
      .filter(s => s.value !== '').map(s => [s.dataset.field, Number(s.value)]),
    tasks: tasks.length,
    paste: document.getElementById('paste').value.length,
  }));
  const keptMap = Object.fromEntries(failed.kept);
  const allKept = Object.keys(MAP).every(k => keptMap[k] === MAP[k]);
  record('G1', '提交失败回到同一弹窗且保留全部选择',
    failed.open && /选择已保留|重试/.test(failed.error) && allKept &&
    failed.kept.length === 14 && failed.tasks === baseTasks && failed.paste === headerless.length,
    `面板=${failed.open} 保留=${failed.kept.length}/14 全一致=${allKept} 任务数=${failed.tasks} 提示="${failed.error.slice(0, 40)}"`);

  // 只改一列再提交：把 v2_scene 换到第 10 列再换回第 9 列，模拟用户纠错。
  await page.selectOption('#dialog [data-field="v2_scene"]', '9');
  await page.selectOption('#dialog [data-field="v2_scene"]', '8');
  await page.click('#t2v-confirm-ok');
  await page.waitForTimeout(1600);
  const retried = await page.evaluate(() => ({
    tasks: tasks.length,
    sample: tasks.at(-1)?.sample,
    v2: Object.values(tasks.at(-1)?.t2v_v2_fields || {}).filter(v => String(v).trim()).length,
    open: !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'),
  }));
  record('G1b', '纠错后重试成功，无需重新粘贴',
    retried.tasks === baseTasks + 1 && retried.sample === 'SL0002' && retried.v2 === 6 && !retried.open &&
    ingestCount() === before + 2,
    `任务数=${retried.tasks} 样本=${retried.sample} v2=${retried.v2} ingest 累计=${ingestCount()}`);
}

/* ---------- G0 只选部分 v1：明确列缺哪些，二次确认才提交 ---------- */
{
  await pasteAndGrab(headerless);
  await page.selectOption('#dialog [data-field="sample_id"]', '1');
  await page.selectOption('#dialog [data-field="target"]', '2');
  await page.selectOption('#dialog [data-field="v1_style"]', '3');
  const before = ingestCount();
  await page.click('#t2v-confirm-ok');
  await page.waitForTimeout(500);
  const partial = await page.evaluate(() => ({
    error: document.getElementById('t2v-confirm-error')?.textContent?.trim() || '',
    label: document.getElementById('t2v-confirm-ok')?.textContent?.trim() || '',
    open: !!document.getElementById('t2v-confirm-ok'),
  }));
  record('G0', '只选部分 v1 时明确提示缺哪些，不静默提交',
    /机标 v1 缺/.test(partial.error) && /内容总结|动态描述|静态描述/.test(partial.error) &&
    /仍按当前选择导入/.test(partial.label) && partial.open && ingestCount() === before,
    `提示="${partial.error.slice(0, 60)}" 按钮="${partial.label}" ingest 未增加=${ingestCount() === before}`);

  await page.click('#t2v-confirm-ok');
  await page.waitForTimeout(1600);
  const forced = await page.evaluate(() => ({ tasks: tasks.length, sample: tasks.at(-1)?.sample }));
  record('G0b', '用户明确二次确认后按当前选择导入',
    forced.tasks === baseTasks + 2 && forced.sample === 'SL0002' && ingestCount() === before + 1,
    `任务数=${forced.tasks} 样本=${forced.sample} ingest=${ingestCount()}`);
}

/* ---------- G3 剪贴板 HTML → 通用 TSV ---------- */
{
  const html = `<table><tbody>
    <tr><td>XH_demo_01</td><td>SL_9001</td>
      <td><a href="https://cdn.example.com/v/a_0001.mp4">点击查看</a></td>
      <td>影视摄影</td><td>一句话总结</td>
      <td>第一段<br>第二段</td><td>静态描述</td><td>基调</td><td>场景</td><td>主体</td>
      <td>元素</td><td>总结</td><td>指令</td></tr>
    <tr><td>XH_demo_02</td><td>SL_9002</td>
      <td><a href="https://cdn.example.com/v/a_0002.mp4">a_0002.mp4</a></td>
      <td>体育</td><td>总结二</td><td>动态二</td><td>静态二</td><td>基调二</td><td>场景二</td><td>主体二</td>
      <td>元素二</td><td>总结二</td><td>指令二</td></tr>
  </tbody></table>`;
  const text = await page.evaluate(htmlText => {
    const paste = document.getElementById('paste');
    paste.value = '';
    paste.focus();
    const dt = new DataTransfer();
    dt.setData('text/html', htmlText);
    dt.setData('text/plain', '浏览器默认文本');
    paste.dispatchEvent(new ClipboardEvent('paste', {
      clipboardData: dt, bubbles: true, cancelable: true,
    }));
    return paste.value;
  }, html);
  const lines = text.split('\n');
  const hasHref = text.includes('https://cdn.example.com/v/a_0001.mp4');
  const keptShown = text.includes('点击查看');
  const multilineQuoted = /"第一段\n第二段"/.test(text);
  // 显示文字只有文件名（不是完整 URL）时，显示文字与真实 href 都要留下，并加引号转义。
  const secondLinkCell = text.includes('"a_0002.mp4\nhttps://cdn.example.com/v/a_0002.mp4"');
  // 13 列/行 → 每行 12 个分隔符，2 行共 24 个；两个「显示文字不是 URL」的链接各追加一次
  // 真实 href，各自带来 1 个引号内换行，所以 2 条逻辑行占 5 个物理行。
  const tabs = (text.match(/\t/g) || []).length;
  record('G3', '剪贴板 HTML 转通用 TSV：保留真实 href 与单元格换行',
    hasHref && keptShown && multilineQuoted && secondLinkCell && tabs === 24 && lines.length === 5,
    `href=${hasHref} 显示文字保留=${keptShown} 多行引号=${multilineQuoted} 文件名+href=${secondLinkCell} 制表符=${tabs} 物理行=${lines.length} 长度=${text.length}`);
  await page.evaluate(() => { document.getElementById('paste').value = ''; });
}

/* ---------- G4 有表头直连：7 列标注行也能建任务 ----------
 * 样本文件含两行：SL0001（只有 v1 四栏）与 SL0002（带 v2 与质检意见）。
 * 后端 merge_into 的既定口径是「同样本但内容不同 → 作为新题追加并标 version_diff」，
 * 所以这一次粘贴应新增 2 题，且 SL0001 那题必须是 annotate / v1=4 / v2=0。
 * （早先这里断言「只加 1 题」，是因为旧 harness 一次只取 parsed_list[0] 建题，
 *   属于验收环境自身的简化，不是产品行为；harness 已改为建全部解析结果。） */
{
  const before = ingestCount();
  const tasksBefore = await page.evaluate(() => tasks.length);
  await pasteAndGrab(withHeader);
  const after = await page.evaluate(count => {
    const fresh = tasks.slice(count);
    const annotate = fresh.find(t => t.sample === 'SL0001');
    const pick = t => (t ? {
      sample: t.sample,
      mode: t.t2v_work_mode,
      v1: Object.values(t.t2v_v1_fields || {}).filter(v => String(v).trim()).length,
      v2: Object.values(t.t2v_v2_fields || {}).filter(v => String(v).trim()).length,
    } : null);
    return {
      open: !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'),
      tasks: tasks.length,
      added: fresh.length,
      samples: fresh.map(t => t.sample),
      annotate: pick(annotate),
    };
  }, tasksBefore);
  record('G4', '有表头直连不弹窗，7 列标注行正常建任务',
    !after.open && after.tasks === tasksBefore + 2 && after.added === 2 &&
    after.samples.includes('SL0001') && after.annotate?.v1 === 4 &&
    after.annotate?.v2 === 0 && after.annotate?.mode === 'annotate' &&
    ingestCount() === before + 1,
    `弹窗=${after.open} 任务数=${after.tasks}(+${after.added}) 新增=${after.samples.join('+')} ` +
    `SL0001 模式=${after.annotate?.mode} v1=${after.annotate?.v1} v2=${after.annotate?.v2}`);
}

/* ---------- G5 Esc 关掉确认窗后，自动抓取不得被永久暂停（返修项 2 根因） ---------- */
{
  await resetPanel();
  const before = ingestCount();
  const tasksBefore = (await page.evaluate(() => tasks.length));
  await page.check('#auto-grab-box');

  // 第一次：自动抓取应当把无表头输入送进确认窗
  await page.fill('#paste', headerless);
  await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));
  let opened = false;
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(400);
    if (await page.evaluate(() => !!document.getElementById('t2v-confirm-ok')
      && !document.getElementById('dialog-layer')?.hidden)) { opened = true; break; }
  }
  const firstOpen = opened;
  // 用 Esc 关闭：这条路径不经过「取消」按钮，旧实现在这里会把暂停开关留在暂停态
  await page.keyboard.press('Escape');
  await page.waitForTimeout(400);
  const closed = await page.evaluate(() => document.getElementById('dialog-layer')?.hidden === true);

  // 第二次：换一条新输入，自动抓取必须仍能弹出确认窗
  const again = headerless.replace(/SL0002/g, 'SL0005').replace(/DEMO_QA_0002/g, 'DEMO_QA_0005');
  await page.fill('#paste', again);
  await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));
  let reopened = false;
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(400);
    if (await page.evaluate(() => !!document.getElementById('t2v-confirm-ok')
      && !document.getElementById('dialog-layer')?.hidden)) { reopened = true; break; }
  }
  const after = await page.evaluate(() => ({
    tasks: tasks.length,
    paste: document.getElementById('paste').value.length,
  }));
  record('G5', 'Esc 关闭确认窗后自动抓取不被永久暂停',
    firstOpen && closed && reopened && after.tasks === tasksBefore && ingestCount() === before,
    `首次弹窗=${firstOpen} Esc 已关闭=${closed} 再次弹窗=${reopened} 任务数=${after.tasks}(原 ${tasksBefore}) ingest=${ingestCount()}`);

  await page.evaluate(() => {
    const cancel = document.getElementById('t2v-confirm-cancel');
    if (cancel) cancel.click();
  });
  await page.waitForTimeout(300);
  await page.uncheck('#auto-grab-box');
  await page.evaluate(() => { document.getElementById('paste').value = ''; });
}

/* ---------- G6 复核原顺序：连续导入后再开自动抓取，新任务仍进确认窗 ---------- */
{
  await resetPanel();
  const before = ingestCount();
  const tasksBefore = (await page.evaluate(() => tasks.length));
  // 再做一次有表头导入，让「连续导入」更接近复核现场
  await pasteAndGrab(withHeader);
  await page.waitForTimeout(600);
  const afterImport = (await page.evaluate(() => tasks.length));

  await page.check('#auto-grab-box');
  await page.waitForTimeout(200);
  const fresh = headerless.replace(/SL0002/g, 'SL0006').replace(/DEMO_QA_0002/g, 'DEMO_CANCEL_0006');
  await page.fill('#paste', fresh);
  await page.evaluate(() => document.getElementById('paste').dispatchEvent(new Event('input', { bubbles: true })));
  let opened = false;
  for (let i = 0; i < 20; i++) {   // 等满 8 秒
    await page.waitForTimeout(400);
    if (await page.evaluate(() => !!document.getElementById('t2v-confirm-ok')
      && !document.getElementById('dialog-layer')?.hidden)) { opened = true; break; }
  }
  const after = await page.evaluate(() => ({
    tasks: tasks.length,
    paste: document.getElementById('paste').value.length,
    checked: document.getElementById('auto-grab-box')?.checked === true,
  }));
  record('G6', '连续导入后开启自动抓取，新任务仍进入确认窗',
    opened && after.checked && after.paste > 0 && after.tasks === afterImport,
    `导入后任务数=${afterImport} 自动抓取=${after.checked} 8 秒内弹窗=${opened} 任务数=${after.tasks} 输入保留=${after.paste} 字 ingest=${ingestCount()}(原 ${before})`);

  await page.evaluate(() => {
    const cancel = document.getElementById('t2v-confirm-cancel');
    if (cancel) cancel.click();
  });
  await page.waitForTimeout(300);
  await page.uncheck('#auto-grab-box');
  await page.evaluate(() => { document.getElementById('paste').value = ''; });
}

/* ---------- G7 可选 ID 位于末尾且被裁空：7 列以上短行也要能建任务（返修项 1） ---------- */
{
  await resetPanel();
  const url = 'https://cdn.example.com/v/g7_0001.mp4';
  const header = ['数据ID', '视频地址', '风格特点v1', '内容总结v1', '动态描述v1', '静态描述v1',
    '基调v2', '场景v2', '主体v2', '画面元素v2', '总结v2', '自然指令v2', '质检意见', 'raw_id'];
  // 12 列：raw_id 与质检意见整列为空，被导出裁掉
  const row = ['SL_9007', url, '影视摄影', '一句话总结', '0-3秒,全景平视', '画面光线明亮',
    '', '', '', '', '', ''];
  const text = [header.join('\t'), row.join('\t')].join('\n');
  const before = ingestCount();
  const tasksBefore = (await page.evaluate(() => tasks.length));
  await pasteAndGrab(text);
  const after = await page.evaluate(() => ({
    // 弹窗按钮隐藏后仍留在 DOM，判定必须带上图层可见性
    open: !document.getElementById('dialog-layer')?.hidden && !!document.getElementById('t2v-confirm-ok'),
    tasks: tasks.length,
    sample: tasks.at(-1)?.sample,
    v1: Object.values(tasks.at(-1)?.t2v_v1_fields || {}).filter(v => String(v).trim()).length,
    error: document.getElementById('input-error')?.textContent?.trim() || '',
    progress: document.getElementById('progress')?.textContent?.trim() || '',
  }));
  record('G7', '可选 ID 在末尾被裁空，12 列行不再误判列数不足',
    !after.open && after.tasks === tasksBefore + 1 && after.sample === 'SL_9007' && after.v1 === 4 &&
    ingestCount() === before + 1,
    `弹窗=${after.open} 任务数=${after.tasks}(原 ${tasksBefore}) 样本=${after.sample} v1=${after.v1} 错误="${after.error.slice(0, 40)}"`);
}

const summary = {
  total: results.length,
  passed: results.filter(r => r.ok).length,
  failed: results.filter(r => !r.ok).length,
  browserErrors: errors,
  results,
  backend: ledger().filter(e => /^(t2v_columns|t2v_preview|ingest)$/.test(e.action))
    .map(e => ({ action: e.action, ok: e.ok ?? null, error: e.error || null, sample: e.sample || null })),
};
fs.writeFileSync(path.join(outDir, 't2v-grab-results.json'), JSON.stringify(summary, null, 2), 'utf8');
fs.writeFileSync(path.join(outDir, 't2v-grab-results.md'), [
  '# T2V 抓取改造验收（方案 §七 B/C）', '',
  `- 结果：${summary.passed}/${summary.total} PASS，浏览器错误 ${errors.length} 条`, '',
  '| 编号 | 用例 | 结果 | 证据 |', '|---|---|---|---|',
  ...results.map(r => `| ${r.id} | ${r.title} | ${r.ok ? 'PASS' : 'FAIL'} | ${r.detail} |`), '',
].join('\n'), 'utf8');

console.log(`\n${summary.passed}/${summary.total} PASS, errors=${errors.length}`);
await browser.close();
process.exit(summary.failed ? 1 : 0);
