/* v4.7.13 返修第二轮：质检 4 个阻断项，生产落盘链浏览器验收（B1–B3）。
 *
 * 与 guard 的区别：harness 已改走生产 `ReviewMixin._review_action` 落盘链，断言
 * 编辑器实际文字 + 真实颜色片段（R2VRichText.read）+ 两份工作稿 + 来源坐标 + 素材状态。
 *
 *  B1 有人标原稿（SL0002）→ 切标注模式（sections）→ isAlternate=true → 备用槽。
 *     主槽（标C 兼容区）一字不动。
 *  B2 无机标（SL0001）→ 切质检模式（markc）→ isAlternate=true → 备用槽。
 *     主槽一字不动。（SL0001 无 v2 来源，写入为空，但 slot 仍正确记录。）
 *  B3 局部颜色（SL0002，备用槽）：same/keep_manual 保留原片段；update 用默认黑。
 *
 * 前端口径：SL0002 有 mark_c → default docMode='markc'；切换到 'sections' 后
 * isAlternate = (mark_c ? docMode==='sections') = true → 备用槽。
 * SL0001 无 mark_c → default docMode='sections'；切换到 'markc' 后
 * isAlternate = (no mark_c ? docMode==='markc') = true → 备用槽。
 *
 * B4（磁盘失败回滚）已有 Python 生产单测充分覆盖，不在此重复。
 */
import { readFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const URL_BASE = process.argv[2];
const LEDGER = process.argv[4] || '';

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

const SECTIONS = ['基调', '场景', '主体', '画面元素', '总结', '自然指令'];

async function readLedger() {
  try { return JSON.parse(await readFile(LEDGER, 'utf8')); }
  catch { return []; }
}
function lastRemap(entries) {
  return [...entries].reverse().find(e => e.action === 't2v_remap') || {};
}

async function boot(sample) {
  await page.goto(URL_BASE, { waitUntil: 'networkidle' });
  await page.waitForFunction(() => typeof tasks !== 'undefined' && tasks.length > 0);
  await page.click('#switch');
  await page.waitForTimeout(400);
  await page.evaluate(s => {
    const item = tasks.find(t => t.sample === s);
    if (item) changeTask(item.id);
  }, sample);
  await page.waitForTimeout(400);
}

/* 直接拉服务端真值：reload() 有 pollBusy 锁，轮询进行中会立即返回、拿不到最新快照。
 * 这里绕开前端缓存，clientFetch(BAASE+'state') 拿服务端当前快照，再叠加编辑器 DOM。
 * 数据断言（两份工作稿、素材、坐标）读服务端；文字/颜色断言读编辑器 DOM。 */
async function state() {
  return page.evaluate(async names => {
    const r = await clientFetch(BASE + 'state');
    const data = await r.json();
    const currentId = window.r2vTask()?.id;
    const t = data.tasks.find(x => x.id === currentId) || data.tasks[0];
    if (!t) return null;
    const target = (t.assets || []).find(a => a.role === 'target') || {};
    const text = {}, runs = {};
    names.forEach((name, index) => {
      const area = document.getElementById('t2v-section-' + index);
      if (!area) { text[name] = null; runs[name] = []; return; }
      text[name] = area.innerText.trim();
      const rr = window.R2VRichText?.read?.(area);
      runs[name] = (rr?.runs || []).map(x => ({
        text: x.text || '', color: (x.color || '').toUpperCase()
      }));
    });
    return {
      id: t.id, sample: t.sample,
      docMode: typeof window.r2vDocMode === 'function' ? window.r2vDocMode() : null,
      text, runs,
      main: { ...(t.sections || {}) }, alt: { ...(t.alternate_sections || {}) },
      mainSaved: !!t.sections_saved, altSaved: !!t.alternate_saved,
      v1: { ...(t.t2v_v1_fields || {}) }, v2: { ...(t.t2v_v2_fields || {}) },
      prov: JSON.parse(JSON.stringify(t.provenance || {})),
      history: t.edit_history_len ?? 0,
      asset: {
        url: target.url || '', ready: !!target.ready,
        fileId: target.fileId || '', size: target.size || 0,
      },
    };
  }, SECTIONS);
}

/* 把稿子摆到指定槽位（走生产 save_sections，含颜色）。
 * 保存后直接 clientFetch 拉服务端真值确认落盘，不依赖被 pollBusy 挡住的 reload()。 */
async function setDraft(values, runs, alternate) {
  const expected = JSON.stringify(values);
  await page.evaluate(async ({ values, runs, alternate }) => {
    const id = window.r2vTask().id;
    const payload = { task: id, alternate, sections: values };
    if (runs) payload.runs = runs;
    await api('save_sections', payload);
    if (typeof window.forgetSectionCache === 'function') window.forgetSectionCache(id);
  }, { values, runs, alternate });
  const key = alternate ? 'alternate_sections' : 'sections';
  await page.waitForFunction(async ({ key, expected }) => {
    const r = await clientFetch(BASE + 'state');
    const data = await r.json();
    const id = window.r2vTask()?.id;
    const t = data.tasks.find(x => x.id === id) || data.tasks[0];
    return t && t[key] && JSON.stringify(t[key]) === expected;
  }, { key, expected }, { timeout: 4000 }).catch(() => {});
  await page.waitForTimeout(200);
}

async function switchMode(mode) {
  // 用真实 UI tab 点击切换（review-tabs 上的 data-doc 按钮）：这是用户真实路径，
  // 且 setDocMode() 会被 reload() 轮询重置回默认，不能用作测试驱动。
  await page.evaluate(m => {
    const tab = document.querySelector(`#review-tabs [data-doc="${m}"]`);
    if (tab && !tab.hidden) tab.click();
  }, mode);
  await page.waitForTimeout(400);
}

async function openRemap() {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.evaluate(() => document.getElementById('t2v-remap').click());
    try {
      await page.waitForFunction(
        () => document.querySelectorAll('#dialog [data-remap]').length > 0,
        null, { timeout: 6000 }
      );
      await page.waitForTimeout(150);
      return;
    } catch (error) {
      if (attempt) {
        const text = await page.evaluate(() =>
          (document.getElementById('dialog')?.textContent || '(无弹窗)').slice(0, 120));
        throw new Error('修正弹窗没有打开：' + text);
      }
      await page.waitForTimeout(400);
    }
  }
}

async function setColumns(pairs, opts = {}) {
  await page.evaluate(({ pairs, onlyEmpty, overwrite }) => {
    for (const [field, index] of Object.entries(pairs)) {
      const sel = document.querySelector(`#dialog [data-remap="${field}"]`);
      if (sel) sel.value = String(index);
    }
    if (onlyEmpty) document.getElementById('remap-only-empty').checked = true;
    if (overwrite) document.getElementById('remap-overwrite').checked = true;
  }, { pairs, onlyEmpty: !!opts.onlyEmpty, overwrite: !!opts.overwrite });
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

function swap(task, a, b) {
  const f = task.prov.fields;
  return { [a]: f[b].column_index, [b]: f[a].column_index };
}

function sameJSON(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

/* ---------- 开局：导入含表头样本 ---------- */
const SAMPLE_TEXT = await readFile('tests/samples/t2v_real_paste_header.tsv', 'utf8');
await page.goto(URL_BASE, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined');
await page.evaluate(t => {
  const ta = document.getElementById('paste');
  ta.value = t;
  ta.dispatchEvent(new Event('input', { bubbles: true }));
}, SAMPLE_TEXT);
await page.click('#grab');
await page.waitForTimeout(1500);

/* ============ B1 有人标 → 标注模式（sections）锁定备用槽 ============ */
/* SL0002 有 mark_c_sections：default docMode='markc'。
 * 顺序要点：先摆稿（setDraft 内部 reload 会把 docMode 重置回 markc），
 * 最后才用真实 tab 点击切到 'sections' → isAlternate=true → 备用槽。
 * openRemapDialog 内只 flushSections（不 reload），docMode 得以保持 sections。 */
{
  await boot('SL0002');
  const before = await state();
  const mainVal = Object.fromEntries(SECTIONS.map(n => [n, '主槽内容·' + n]));
  const altVal = { ...before.v2 };
  await setDraft(mainVal, null, false);   // 主槽（标C 兼容区）
  await setDraft(altVal, null, true);      // 备用槽
  await switchMode('sections');            // 关键：先摆稿再切模式
  const st = await state();
  await openRemap();
  await setColumns(swap(st, 'v2_scene', 'v2_subject'));
  await preview();
  const done = await apply();
  const after = await state();
  const entries = await readLedger();
  const rec = lastRemap(entries);
  const altUpdated = after.alt['场景'] === st.v2['主体'].trim();
  const mainIntact = sameJSON(after.main, mainVal);
  const slotLocked = rec.slot?.alternate === true && rec.slot?.mode === 'sections';
  if (!mainIntact) {
    console.log('  [B1诊断] 摆稿后主槽=', JSON.stringify(st.main['场景']),
      ' 应用后主槽=', JSON.stringify(after.main['场景']));
  }
  record('B1', '有人标→标注模式锁定备用槽，主槽一字不动',
    slotLocked && altUpdated && mainIntact,
    `slot=${JSON.stringify(rec.slot)} 备用场景前12="${(after.alt['场景'] || '').slice(0, 12)}" ` +
    `主槽场景="${(after.main['场景'] || '').slice(0, 12)}" 主槽不动=${mainIntact} 弹窗关闭=${done.closed}`);
}

/* ============ B2 无机标 → 质检模式（markc）锁定备用槽 ============ */
/* SL0001 无 mark_c_sections 且只有 7 列、没有 v2 内容（这就是「无机标」形态）。
 * 用它真实存在的 v1 列（style↔summary，col 3↔4）做 swap。
 * default docMode='sections' → 切到 'markc' → isAlternate=true → 备用槽。
 * 验证点：slot 锁 markc/备用槽；主槽一字不动。 */
{
  await boot('SL0001');
  const st0 = await state();
  const mainVal = Object.fromEntries(SECTIONS.map(n => [n, '主槽·' + n]));
  const altVal = Object.fromEntries(SECTIONS.map(n => [n, '质检人工·' + n]));
  await setDraft(mainVal, null, false);
  await setDraft(altVal, null, true);
  await switchMode('markc');            // 关键：无机标切到 markc
  await openRemap();
  await setColumns(swap(st0, 'v1_style', 'v1_summary'));
  const diff = await preview();
  const done = await apply();
  const after = await state();
  const entries = await readLedger();
  const rec = lastRemap(entries);
  const mainIntact = sameJSON(after.main, mainVal);
  const slotLocked = rec.slot?.alternate === true && rec.slot?.mode === 'markc';
  record('B2', '无机标→质检模式锁定备用槽，主槽一字不动',
    slotLocked && mainIntact,
    `slot=${JSON.stringify(rec.slot)} 主槽不动=${mainIntact} 弹窗关闭=${done.closed} 对照=${diff.slice(0, 50)}`);
}

/* ============ B3 局部颜色保留 ============ */
/* SL0002 备用槽：来源值 + 颜色片段（红/蓝各半）。只换「总结/自然指令」两列。
 *   基调/场景/主体/画面元素：same → 颜色片段原样保留。
 *   总结：人工改过 → keep_manual → 颜色片段原样保留。
 *   自然指令：update → 来源无颜色 → 用默认黑。 */
{
  await boot('SL0002');
  const before = await state();
  const work = { ...before.v2 };
  work['总结'] = '人工改过的总结';
  const runs = {};
  for (const n of SECTIONS) {
    const v = work[n] || '';
    if (!v) { runs[n] = []; continue; }
    const cut = Math.max(1, Math.floor(v.length / 2));
    runs[n] = [{ text: v.slice(0, cut), color: 'red' }, { text: v.slice(cut), color: 'blue' }];
  }
  await setDraft(work, runs, true);          // 备用槽（含颜色）
  await switchMode('sections');              // 让 DOM 显示备用槽
  await page.waitForTimeout(200);
  const st = await state();
  await openRemap();
  await setColumns(swap(st, 'v2_summary', 'v2_instruction'));
  await preview();
  const done = await apply();
  // 前端 apply() 成功后 reload() 会把 docMode 重置回默认（markc），
  // 必须重新切回 sections 才能看到备用槽的颜色。
  await switchMode('sections');
  await page.waitForTimeout(200);
  const after = await state();
  const keepFields = ['基调', '场景', '主体', '画面元素'];
  const keepOk = keepFields.every(n => sameJSON(after.runs[n], runs[n]));
  const manualOk = sameJSON(after.runs['总结'], runs['总结']) &&
                   after.text['总结'] === '人工改过的总结';
  const instrRuns = after.runs['自然指令'] || [];
  const instrIsBlack = instrRuns.length > 0 &&
    instrRuns.every(r => r.color === 'BLACK' || r.color === '#1F2329');
  record('B3', '局部颜色：same/keep_manual 保留片段，update 用默认黑',
    keepOk && manualOk && instrIsBlack,
    `保留片段=${keepOk} 人工保留=${manualOk} ` +
    `自然指令色=${JSON.stringify((instrRuns || []).slice(0, 2))}`);
}

await browser.close();
console.log(`\n${results.filter(r => r.ok).length}/${results.length} PASS, errors=${errors.length}`);
if (errors.length) console.log('浏览器错误:', errors.slice(0, 3).join(' | '));
process.exit(errors.length === 0 && results.every(r => r.ok) ? 0 : 1);
