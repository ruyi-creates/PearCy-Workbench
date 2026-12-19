/* v4.7.12 返修验收：质检提出的 5 组阻断问题，10 条反例。
 *
 * 与上一版验收的区别：断言对象是**用户真正会看到并复制出去的东西**——
 *   · 六栏编辑器里的实际文字（不是后台 t2v_v2_fields）
 *   · 目标素材的 url / ready / fileId / size（不是"任务数没变"）
 *   · 修改历史条数、来源坐标（不是"弹窗关掉了"）
 * 后端到底收到什么，从动作台账（第三个参数）里核对，不靠页面自述。
 */
import { readFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const URL_BASE = process.argv[2];
const OUT = process.argv[3] || '.';
const LEDGER = process.argv[4] || '';
const SAMPLE = process.env.R2V_SAMPLE_PATH ||
  'tests/samples/t2v_real_paste_header.tsv';

const results = [];
function record(id, title, ok, detail) {
  results.push({ id, title, ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'} ${id} ${title} — ${detail}`);
}

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage();
const errors = [];
page.on('pageerror', e => errors.push(String(e)));
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });

/* ---------- 台账：只看后端真收到了什么 ---------- */
let ledgerEntries = [];
async function readLedger() {
  try { ledgerEntries = JSON.parse(await readFile(LEDGER, 'utf8')); }
  catch { ledgerEntries = []; }
  return ledgerEntries;
}
function lastRemap() {
  return [...ledgerEntries].reverse().find(e => e.action === 't2v_remap' && !e.dry_run) || {};
}

/* ---------- 页面操作 ---------- */
const SECTIONS = ['基调', '场景', '主体', '画面元素', '总结', '自然指令'];

async function boot() {
  await page.goto(URL_BASE, { waitUntil: 'networkidle' });
  await page.waitForFunction(() => typeof tasks !== 'undefined' && tasks.length > 0);
  await page.click('#switch');
  await page.waitForTimeout(500);
  await page.evaluate(() => {
    const item = tasks.find(t => t.sample === 'SL0002');
    if (item) changeTask(item.id);
  });
  await page.waitForTimeout(500);
}

async function state() {
  return page.evaluate(names => {
    const t = window.r2vTask();
    // 客户端把角色统一成 target；url 是媒体地址，不是来源地址。
    const target = (t.assets || []).find(a => a.role === 'target') || {};
    const text = {};
    names.forEach((name, index) => {
      const area = document.getElementById('t2v-section-' + index);
      text[name] = area ? area.innerText.trim() : null;
    });
    return {
      id: t.id, sample: t.sample, count: tasks.length,
      text, saved: {...(t.sections || {})},
      v1: {...(t.t2v_v1_fields || {})}, v2: {...(t.t2v_v2_fields || {})},
      prov: JSON.parse(JSON.stringify(t.provenance || {})),
      history: t.edit_history_len ?? 0,
      asset: {url: target.url || '', ready: !!target.ready, fileId: target.fileId || '',
              size: target.size || 0},
      sectionsSaved: !!t.sections_saved,
    };
  }, SECTIONS);
}

/* 把工作稿设成指定内容——每个场景都先摆好底稿，避免上一个场景的改动串台。 */
async function setDraft(values) {
  await page.evaluate(async v => {
    const id = window.r2vTask().id;
    await api('save_sections', { task: id, sections: v });
    // 服务端稿子刚被改写：本地「待保存/已确认」缓存必须作废，
    // 否则合并快照时旧值会盖回来（生产里由就地修正后的 forgetSectionCache 负责）。
    if (typeof window.forgetSectionCache === 'function') {
      window.forgetSectionCache(id);
      await reload();
      renderSections();
    }
  }, values);
  await page.waitForTimeout(300);
}

async function openRemap() {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.evaluate(() => document.getElementById('t2v-remap').click());
    try {
      await page.waitForFunction(
        () => document.querySelectorAll('#dialog [data-remap]').length > 0, null, { timeout: 6000 }
      );
      await page.waitForTimeout(150);
      return;
    } catch (error) {
      if (attempt) {
        const text = await page.evaluate(() =>
          (document.getElementById('dialog')?.textContent || '(无弹窗)').replace(/\s+/g, ' ').slice(0, 120));
        throw new Error('修正弹窗没有打开：' + text);
      }
      await page.waitForTimeout(400);
    }
  }
}

async function setColumns(pairs, { onlyEmpty = false, overwrite = false } = {}) {
  await page.evaluate(({ pairs: p, onlyEmpty: oe, overwrite: ow }) => {
    for (const [field, index] of Object.entries(p)) {
      const sel = document.querySelector(`#dialog [data-remap="${field}"]`);
      if (sel) sel.value = String(index);
    }
    if (oe) document.getElementById('remap-only-empty').checked = true;
    if (ow) document.getElementById('remap-overwrite').checked = true;
  }, { pairs, onlyEmpty, overwrite });
}

async function preview() {
  await page.click('#remap-preview');
  await page.waitForTimeout(600);
  return page.evaluate(() => document.getElementById('remap-diff')?.textContent || '');
}

async function apply() {
  await page.click('#remap-apply');
  await page.waitForTimeout(900);
  return page.evaluate(() => ({
    closed: !!document.getElementById('dialog-layer')?.hidden,
    toast: document.getElementById('toast')?.textContent || '',
    error: document.getElementById('remap-error')?.textContent || '',
  }));
}

async function colOf(field) {
  return page.evaluate(f => window.r2vTask().provenance.fields[f]?.column_index, field);
}

/* ---------- 开局：导入一次，后面各场景共用 -------- */
const SAMPLE_TEXT = await readFile(SAMPLE, 'utf8');
await page.goto(URL_BASE, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined');
await page.evaluate(t => {
  const ta = document.getElementById('paste');
  ta.value = t;
  ta.dispatchEvent(new Event('input', { bubbles: true }));
}, SAMPLE_TEXT);
await page.click('#grab');
await page.waitForTimeout(1500);
await boot();

const base = await state();
const sourceV2 = {...base.v2};

/* ================= R1 ================= */
/* 问题1：交换「场景/主体」后，编辑器里的文字必须真的互换，而不是只有后台字段变了。 */
{
  await boot();
  await setDraft(sourceV2);
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  await openRemap();
  await setColumns({ v2_scene: subjectCol, v2_subject: sceneCol });
  await preview();
  const done = await apply();
  const after = await state();
  const okText = after.text['场景'] === before.v2['主体'].trim() &&
                 after.text['主体'] === before.v2['场景'].trim();
  record('R1', '交换两栏后页面工作稿真的互换',
    okText && after.text['场景'] !== before.text['场景'],
    `场景前12字=${(after.text['场景'] || '').slice(0, 12)} 期望=${(before.v2['主体'] || '').slice(0, 12)} 样本=${before.sample} 主体源=${(before.v2['主体'] || '[空]').slice(0, 8)} 弹窗关闭=${done.closed}`);
}

/* ================= R2 ================= */
/* 问题2：人工改过的字段默认保留，且对照要说明「人工改过，保留」。 */
{
  await boot();
  const baseline = {...sourceV2, '场景': '人工改过的场景文字'};
  await setDraft(baseline);
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  await openRemap();
  await setColumns({ v2_scene: subjectCol, v2_subject: sceneCol });
  const diff = await preview();
  await apply();
  const after = await state();
  const labelled = /人工改过/.test(diff);
  const kept = after.text['场景'] === '人工改过的场景文字';
  record('R2', '人工改过的字段保留且对照写明保留理由',
    labelled && kept,
    `对照含「人工改过」=${labelled} 场景=${(after.text['场景'] || '').slice(0, 14)}`);
}

/* ================= R3 ================= */
/* 问题2：显式「覆盖人工修改」必须真正改掉可见稿与保存稿。 */
{
  await boot();
  await setDraft({...sourceV2, '场景': '人工改过的场景文字'});
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  await openRemap();
  await setColumns({ v2_scene: subjectCol, v2_subject: sceneCol }, { overwrite: true });
  await preview();
  await apply();
  const after = await state();
  const expect = (before.v2['主体'] || '').trim();
  record('R3', '覆盖人工修改后可见稿与保存稿都更新',
    after.text['场景'] === expect && (after.saved['场景'] || '').trim() === expect,
    `可见=${(after.text['场景'] || '').slice(0, 12)} 保存=${(after.saved['场景'] || '').slice(0, 12)} 期望=${expect.slice(0, 12)}`);
}

/* ================= R4 ================= */
/* 问题2：输入后立刻打开修正，对照必须基于刚输入的内容（先保存再对照）。 */
{
  await boot();
  await setDraft({...sourceV2});
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  // 只输入、不等待自动保存计时器，紧接着打开对照
  await page.evaluate(() => {
    const area = document.getElementById('t2v-section-1');
    area.focus();
    area.textContent = '刚输入还没保存的场景';
    area.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await openRemap();
  await setColumns({ v2_scene: subjectCol, v2_subject: sceneCol });
  const diff = await preview();
  await page.evaluate(() => document.getElementById('remap-cancel').click());
  await page.waitForTimeout(200);
  // 只有「先保存」才会把刚输入的内容判成人工改动而保留
  record('R4', '打开对照前先保存当前编辑',
    /场景[\s\S]{0,40}人工改过/.test(diff.replace(/\s+/g, ' ')),
    `对照=${diff.replace(/\s+/g, ' ').slice(0, 90)}`);
}

/* ================= R5 ================= */
/* 问题3：目标 URL 没变 → 显示「不变」，不换素材、不动 ready/fileId/size。 */
{
  await boot();
  await setDraft({...sourceV2});
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  await openRemap();
  await setColumns({ v2_scene: subjectCol, v2_subject: sceneCol });
  const diff = await preview();
  await apply();
  await readLedger();
  const after = await state();
  const shownSame = /目标视频[\s\S]{0,30}不变/.test(diff.replace(/\s+/g, ' '));
  const assetSame = JSON.stringify(after.asset) === JSON.stringify(before.asset);
  const entry = lastRemap();
  record('R5', '目标视频未变显示不变且素材状态不受影响',
    shownSame && assetSame && !entry.target_changed,
    `对照含不变=${shownSame} 素材=${JSON.stringify(after.asset)} 台账target_changed=${entry.target_changed}`);
}

/* ================= R6 ================= */
/* 问题3：完全不改 → 不写任务、不换素材、不新增历史、来源坐标不动。 */
{
  await boot();
  await setDraft({...sourceV2});
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  await openRemap();
  await setColumns({ v2_scene: sceneCol, v2_subject: subjectCol });
  const diff = await preview();
  const done = await apply();
  const after = await state();
  const untouched = JSON.stringify(after.prov) === JSON.stringify(before.prov) &&
    after.history === before.history &&
    JSON.stringify(after.asset) === JSON.stringify(before.asset) &&
    after.count === before.count;
  record('R6', '没有任何变化时不写任务不换素材不加历史',
    untouched && /不会改变任何字段/.test(diff),
    `历史=${before.history}→${after.history} 素材一致=${JSON.stringify(after.asset) === JSON.stringify(before.asset)} 提示=${done.toast}`);
}

/* ================= R7 ================= */
/* 问题4：只改 v2，v1 的正文与来源坐标一个字节都不许动。 */
{
  await boot();
  await setDraft({...sourceV2});
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  await openRemap();
  await setColumns({ v2_scene: subjectCol, v2_subject: sceneCol });
  await preview();
  await apply();
  const after = await state();
  const v1Fields = ['v1_style', 'v1_summary', 'v1_dynamic', 'v1_static'];
  const provSame = v1Fields.every(f =>
    JSON.stringify(after.prov.fields[f]) === JSON.stringify(before.prov.fields[f]));
  const v1Same = JSON.stringify(after.v1) === JSON.stringify(before.v1);
  record('R7', '只改 v2 时 v1 正文与来源坐标完全不动',
    provSame && v1Same,
    `v1正文一致=${v1Same} v1坐标一致=${provSame} 例=${JSON.stringify(after.prov.fields.v1_style)}`);
}

/* ================= R8 ================= */
/* 验收1：块由实际变化推导，后端收到的不是「全部块」。 */
{
  await boot();
  await setDraft({...sourceV2});
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  await openRemap();
  await setColumns({ v2_scene: subjectCol, v2_subject: sceneCol });
  await preview();
  await apply();
  await readLedger();
  const v2Entry = lastRemap();

  const styleCol = await colOf('v1_style');
  const summaryCol = await colOf('v1_summary');
  await openRemap();
  await setColumns({ v1_style: summaryCol, v1_summary: styleCol });
  await preview();
  await apply();
  await readLedger();
  const v1Entry = lastRemap();

  const okV2 = JSON.stringify(v2Entry.blocks_used) === JSON.stringify(['docs_v2']);
  const okV1 = JSON.stringify(v1Entry.blocks_used) === JSON.stringify(['docs_v1']);
  record('R8', '块按实际变化的列推导，不再提交全部块',
    okV2 && okV1,
    `改v2→${JSON.stringify(v2Entry.blocks_used)} 改v1→${JSON.stringify(v1Entry.blocks_used)}`);
}

/* ================= R9 ================= */
/* 问题5：ID 控件本批隐藏，且后端拒绝改 ID 列（不留「看似能改」）。 */
{
  await boot();
  await openRemap();
  const controls = await page.evaluate(() => [...document.querySelectorAll('#dialog [data-remap]')]
    .map(s => s.dataset.remap));
  const hasId = controls.includes('sample_id') || controls.includes('raw_id');
  const before = await state();
  const rejected = await page.evaluate(async () => {
    const t = window.r2vTask();
    const current = t.provenance.fields.sample_id.column_index;
    const other = current === 0 ? 1 : 0;
    try {
      await api('t2v_remap', { task: t.id, columns: { sample_id: other }, dry_run: true });
      return '';
    } catch (error) { return error.message || 'error'; }
  });
  await page.evaluate(() => document.getElementById('remap-cancel')?.click());
  await page.waitForTimeout(200);
  const after = await state();
  record('R9', 'ID 控件隐藏且改 ID 列被明确拒绝',
    !hasId && /不支持/.test(rejected) && after.id === before.id,
    `控件=${controls.length}个 含ID=${hasId} 拒绝信息=${rejected.slice(0, 40)}`);
}

/* ================= R10 ================= */
/* 验收4：所选块的来源坐标跟着新列走（追溯原值也换列）。 */
{
  await boot();
  await setDraft({...sourceV2});
  const before = await state();
  const sceneCol = before.prov.fields.v2_scene.column_index;
  const subjectCol = before.prov.fields.v2_subject.column_index;
  const expectRaw = (before.v2['主体'] || '').slice(0, 20);
  await openRemap();
  await setColumns({ v2_scene: subjectCol, v2_subject: sceneCol });
  await preview();
  await apply();
  const after = await state();
  const sceneNow = after.prov.fields.v2_scene;
  const okCol = sceneNow && sceneNow.column_index === subjectCol;
  const okRaw = sceneNow && String(sceneNow.raw_preview || '').startsWith(expectRaw.slice(0, 12));
  record('R10', '所选块的来源坐标随新列更新',
    okCol && okRaw,
    `场景列=${sceneNow?.column_index} 期望=${subjectCol} 追溯原值=${String(sceneNow?.raw_preview || '').slice(0, 14)}`);
}

await readLedger();
console.log(`\n${results.filter(r => r.ok).length}/${results.length} PASS, errors=${errors.length}`);
if (errors.length) console.log('浏览器错误:', errors.slice(0, 3).join(' | '));
await browser.close();
process.exit(errors.length === 0 && results.every(r => r.ok) ? 0 : 1);
