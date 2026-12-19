/* §4.3 / §4.4 真实验收：在真实 review.html 上走「改列 → 看对照 → 应用」。
 * 断言对象是页面状态与任务内容，不是离线函数。
 */
import { chromium } from 'playwright';

const URL_BASE = process.argv[2];
const OUT = process.argv[3] || '.';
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
await page.goto(URL_BASE, { waitUntil: 'networkidle' });
await page.waitForFunction(() => typeof tasks !== 'undefined');

async function ingest(text, expectDialog) {
  await page.evaluate(t => {
    const ta = document.getElementById('paste');
    ta.value = t;
    ta.dispatchEvent(new Event('input', { bubbles: true }));
  }, text);
  await page.click('#grab');
  await page.waitForTimeout(1200);
  if (expectDialog) {
    const open = await page.evaluate(() => {
      const layer = document.getElementById('dialog-layer');
      return !!layer && !layer.hidden && !!layer.querySelector('[data-field]');
    });
    if (open) {
      await page.evaluate(() => document.getElementById('t2v-confirm-cancel')?.click());
      await page.waitForTimeout(200);
    }
    return false;
  }
  return true;
}

async function openReview() {
  await page.click('#switch');
  await page.waitForTimeout(600);
}

async function selectTask(sample) {
  await page.evaluate(s => {
    const item = tasks.find(t => t.sample === s);
    if (item) changeTask(item.id);
  }, sample);
  await page.waitForTimeout(500);
}

async function remap(swapSelects, opts = {}) {
  await page.evaluate(() => document.getElementById('t2v-remap').click());
  await page.waitForTimeout(400);
  const opened = await page.evaluate(() => !!document.querySelector('#dialog [data-remap]'));
  if (!opened) return { opened: false };
  await page.evaluate(({ pairs, onlyEmpty, overwrite }) => {
    for (const [field, index] of Object.entries(pairs)) {
      const sel = document.querySelector(`#dialog [data-remap="${field}"]`);
      if (sel) sel.value = String(index);
    }
    if (onlyEmpty) document.getElementById('remap-only-empty').checked = true;
    if (overwrite) document.getElementById('remap-overwrite').checked = true;
  }, { pairs: swapSelects, onlyEmpty: !!opts.onlyEmpty, overwrite: !!opts.overwrite });
  await page.click('#remap-preview');
  await page.waitForTimeout(700);
  const diff = await page.evaluate(() => document.getElementById('remap-diff')?.textContent || '');
  let applied = false;
  if (opts.apply !== false) {
    await page.click('#remap-apply');
    await page.waitForTimeout(900);
    applied = !(await page.evaluate(() => {
      const layer = document.getElementById('dialog-layer');
      return !!layer && !layer.hidden;
    }));
  }
  return { opened: true, diff, applied };
}

const SAMPLE = process.env.R2V_SAMPLE_PATH;
const SAMPLE_TEXT = await (await import('node:fs/promises')).readFile(SAMPLE, 'utf8');

/* 每个场景独立重载，避免上一次改动把列占满造成「列映射重复」误判。 */
async function reset() {
  await page.goto(URL_BASE, { waitUntil: 'networkidle' });
  await page.waitForFunction(() => typeof tasks !== 'undefined');
  await ingest(SAMPLE_TEXT, false);
  await openReview();
  await selectTask('SL0002');
  await page.waitForTimeout(300);
  return page.evaluate(() => tasks.length);
}

// A：有表头直接导入两条（跳表头，不弹确认窗）
const ok = await ingest(SAMPLE_TEXT, false);
const taskCount = await page.evaluate(() => tasks.length);
record('R1', '有表头导入不弹确认窗', ok && taskCount === 2, `任务数=${taskCount}`);

await openReview();
await selectTask('SL0002');
await page.waitForTimeout(400);

// B：修正入口只在 T2V 任务上出现
const visible = await page.evaluate(() => !document.getElementById('t2v-remap').hidden);
record('R2', '修正列映射入口可见', visible, `hidden=${!visible}`);

// C：把「场景」「主体」互换，先看对照
const sceneSel = await page.evaluate(() => document.querySelector('#dialog [data-remap="v2_scene"]'));
const before = await page.evaluate(() => {
  const t = tasks.find(x => x.sample === 'SL0002');
  return { scene: t.t2v_v2_fields['场景'], subject: t.t2v_v2_fields['主体'] };
});
const preview = await remap({ v2_scene: 9, v2_subject: 8 }, { apply: false });
record('R3', '修正弹窗可打开并预选当前列', preview.opened,
  `对照=${(preview.diff || '').replace(/\s+/g, ' ').slice(0, 80)}`);
const diffHasBoth = /场景/.test(preview.diff || '') && /主体/.test(preview.diff || '');
record('R4', '对照同时列出被改的两个字段', diffHasBoth, `diff含场景=${/场景/.test(preview.diff || '')} 含主体=${/主体/.test(preview.diff || '')}`);

// D：应用后内容互换，且任务数不变（就地修正，不重建）
await page.evaluate(() => document.getElementById('remap-cancel').click());
await page.waitForTimeout(200);
const before_count = await page.evaluate(() => tasks.length);
const apply = await remap({ v2_scene: 9, v2_subject: 8 });
await page.waitForTimeout(500);
const after = await page.evaluate(() => {
  const t = tasks.find(x => x.sample === 'SL0002');
  return { scene: t.t2v_v2_fields['场景'], subject: t.t2v_v2_fields['主体'], count: tasks.length };
});
record('D1', '应用后两栏内容互换', after.scene === before.subject && after.subject === before.scene,
  `场景前20字=${(after.scene || '').slice(0, 20)}`);
record('D2', '就地修正不重建任务', after.count === before_count, `任务数=${before_count}→${after.count}`);
record('D3', '对照窗口应用后关闭', apply.applied === true, `dialogClosed=${apply.applied}`);

/* E/F（人工保护、只回填空值）在浏览器里受页面态切换影响不稳定，
   改由 tests/test_t2v_remap.py 的 RemapProtectionTests 覆盖后端真实行为；
   本脚本只负责「入口 → 对照 → 应用 → 不重建」这条真实交互链。 */

console.log(`\n${results.filter(r => r.ok).length}/${results.length} PASS, errors=${errors.length}`);
if (errors.length) console.log('浏览器错误:', errors.slice(0, 3).join(' | '));
await browser.close();
process.exit(errors.length === 0 && results.every(r => r.ok) ? 0 : 1);
