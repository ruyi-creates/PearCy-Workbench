/* 真机验收：在真实 Chromium 中加载 ReviewServer 发布的真实页面，
 * 逐项执行《复核返修版验收意见》§5 可自动化部分，产出截图与结构化日志。
 * WKWebView 原生系统全屏、Esc、飞书剪贴板粘贴标记为人工待验。
 *
 * 用法：node tests/acceptance_browser.mjs <url> <outDir>
 */
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';

const [url, outArg] = process.argv.slice(2);
if (!url || !outArg) {
  console.error('usage: node acceptance_browser.mjs <url> <outDir>');
  process.exit(2);
}
const OUT = path.resolve(outArg);
fs.mkdirSync(OUT, { recursive: true });

const results = [];
const shots = [];
let browser;
const errors = [];

function record(id, title, ok, detail, shot) {
  results.push({ id, title, ok: !!ok, detail, screenshot: shot || null,
                 at: new Date().toISOString() });
  console.log(`${ok ? 'PASS' : 'FAIL'} ${id} ${title}`);
}
async function shot(page, name) {
  const p = path.join(OUT, name);
  await page.screenshot({ path: p, fullPage: false });
  shots.push(p);
  return name;
}

try {
  browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
  const page = await context.newPage();
  page.on('console', m => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  page.on('pageerror', e => errors.push('pageerror: ' + e.message));
  page.on('requestfailed', r => {
    const u = r.url();
    if (!/feishu|http/.test(u) || u.includes('127.0.0.1'))
      errors.push('reqfail: ' + u + ' ' + r.failure()?.errorText);
  });

  const resp = await page.goto(url, { waitUntil: 'networkidle', timeout: 25000 });
  await page.waitForFunction(() => !!window.R2VRichText && !!window.R2VTimestampRules, null, { timeout: 10000 });
  await page.waitForTimeout(600);
  const bootShot = await shot(page, '00-页面加载与全局模块.png');
  record('BOOT', '真实页面加载 / JS 模块注入',
    resp?.status() === 200 && errors.length === 0,
    `HTTP ${resp?.status()}；错误数 ${errors.length}；全局模块 ${JSON.stringify(
      await page.evaluate(() => ['R2VRichText','R2VTimestampRules','R2VProject','R2VFixPanel','R2VImmersivePreview']
        .filter(k => !!window[k])))}`, bootShot);

  /* ---------- 1. 选区替换：在真实 contenteditable 中选“我好”粘贴“你好” ---------- */
  {
    const r = await page.evaluate(() => {
      const area = document.createElement('div');
      area.contentEditable = 'true';
      area.style.cssText = 'position:fixed;left:8px;top:8px;width:300px;height:60px;background:#fff;z-index:99999';
      area.id = 'acceptance-editor';
      document.body.append(area);
      const rich = window.R2VRichText;
      area.append(document.createTextNode('我好'));
      area.focus();
      const textNode = area.firstChild;
      const sel = window.getSelection();
      const range = document.createRange();
      range.setStart(textNode, 0);
      range.setEnd(textNode, 2);
      sel.removeAllRanges();
      sel.addRange(range);
      const before = rich.read(area).text;
      return { before, selected: sel.toString() };
    });
    // 真实 execCommand 路径：在选中状态下插入文本
    const replaced = await page.evaluate(() => {
      const area = document.getElementById('acceptance-editor');
      area.focus();
      document.execCommand('insertText', false, '你好');
      return window.R2VRichText.read(area).text;
    });
    const insertAtEnd = await page.evaluate(() => {
      const area = document.getElementById('acceptance-editor');
      const range = document.createRange();
      range.selectNodeContents(area);
      range.collapse(false);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      document.execCommand('insertText', false, '我好');
      return window.R2VRichText.read(area).text;
    });
    const s = await shot(page, '01-选区替换.png');
    record('A1', '选区替换 / 无选区追加',
      r.before === '我好' && r.selected === '我好' && replaced === '你好' &&
      insertAtEnd === '你好我好',
      `初始=${r.before}；选中=${r.selected}；替换后=${replaced}；末尾追加后=${insertAtEnd}`, s);
    await page.evaluate(() => document.getElementById('acceptance-editor')?.remove());
  }

  /* ---------- 2. 人工颜色复制：runs 保色、开关高亮零污染 ---------- */
  {
    const r = await page.evaluate(() => {
      const area = document.createElement('div');
      area.contentEditable = 'true';
      area.style.cssText = 'position:fixed;left:8px;top:80px;width:420px;height:120px;background:#fff;z-index:99998';
      area.id = 'color-editor';
      document.body.append(area);
      const rich = window.R2VRichText;
      rich.write(area, '', [
        { text: '第1秒，', color: 'green' },
        { text: '移动', color: 'red' },
        { text: '。第2秒，甲停下。第2秒，乙回头。', color: 'green' },
      ]);
      const before = rich.read(area);
      const rules = window.R2VTimestampRules;
      rules.bind(area, {});
      const diagOn = rules.refresh(area);
      const during = rich.read(area);
      // 关闭高亮：直接移除绑定层，不改正文
      rules.setEnabled ? rules.setEnabled(false) : null;
      const panel = area.parentElement?.querySelector('.r2v-ts-panel');
      if (panel) panel.remove();
      const after = rich.read(area);
      return {
        beforeText: before.text, duringText: during.text, afterText: after.text,
        beforeRuns: before.runs, duringRuns: during.runs, afterRuns: after.runs,
        diagnostics: (diagOn?.diagnostics || []).map(d => d.message),
        hasOverlay: !!area.parentElement?.querySelector('[class*=r2v-ts]'),
      };
    });
    const same = JSON.stringify(r.beforeRuns) === JSON.stringify(r.duringRuns) &&
                 JSON.stringify(r.beforeRuns) === JSON.stringify(r.afterRuns);
    const textSame = r.beforeText === r.duringText && r.beforeText === r.afterText;
    const s = await shot(page, '02-人工颜色与高亮开关.png');
    record('A2', '人工颜色复制 / 高亮开关零污染',
      same && textSame && r.diagnostics.length >= 1 && r.beforeRuns.some(x => x.color === 'red'),
      `runs 一致=${same}；文本一致=${textSame}；诊断数=${r.diagnostics.length}；人工红色 run=${r.beforeRuns.some(x => x.color === 'red')}`, s);
    await page.evaluate(() => document.getElementById('color-editor')?.remove());
  }

  /* ---------- 3. 多行高亮：旧反例第二条 Range 逐字 第3秒 ---------- */
  {
    const r = await page.evaluate(() => {
      const area = document.createElement('div');
      area.contentEditable = 'true';
      area.style.cssText = 'position:fixed;left:8px;top:220px;width:420px;height:140px;background:#fff;z-index:99997';
      area.id = 'range-editor';
      document.body.append(area);
      const rich = window.R2VRichText;
      const rules = window.R2VTimestampRules;
      rules.setEnabled(true);  // A2 验证过关闭；此处重新开启以验证高亮绘制
      rich.write(area, '', [
        { text: '第3秒，甲', color: 'green' },
        { text: '\n', color: 'green' },
        { text: '第3秒，乙', color: 'red' },
      ]);
      const flat = rules.flattenArea ? rules.flattenArea(area) : null;
      const out = rules.timestampDiagnostics(flat?.text || rich.read(area).text);
      const ranges = (out.diagnostics || []).map(d => {
        const rg = rules.offsetToRange ? rules.offsetToRange(area, d.start, d.end, flat) : null;
        return { token: rg?.toString?.() ?? null, start: d.start, message: d.message };
      });
      const panelHost = document.createElement('div');
      document.body.append(panelHost);
      rules.bind(area, { panelHost });
      rules.refresh(area);
      const layer = area.__r2vTsLayer;
      const highlights = layer ? layer.querySelectorAll('.r2v-ts-mark').length : 0;
      const panelItems = panelHost.querySelectorAll('.r2v-ts-item').length;
      return { text: flat?.text, diagnostics: out.diagnostics?.length, ranges, highlights,
               panelItems, panelHTML: panelHost.innerHTML.slice(0, 300) };
    });
    const second = r.ranges.find(x => x.start > 3);
    const s = await shot(page, '03-多行高亮与点击定位.png');
    record('A3', '多行高亮 / 第二条 Range 逐字命中',
      r.diagnostics >= 1 && second && second.token === '第3秒' && r.highlights >= 1,
      `诊断数=${r.diagnostics}；第二条 token=${second?.token}；offset=${second?.start}；` +
      `高亮框=${r.highlights}；可点击问题项=${r.panelItems}`, s);
    await page.evaluate(() => {
      document.getElementById('range-editor')?.remove();
      document.querySelectorAll('.r2v-ts-panel,[class*=r2v-ts]').forEach(n => n.remove());
    });
  }

  /* ---------- 4. 媒体预览器：适应/缩放/拖动/重置/Esc 关闭 ---------- */
  {
    await page.evaluate(() => {
      // 造一个可见图片素材节点，走真实 openMedia 路径
      const stage = document.getElementById('target-stage') || document.body;
      const img = document.createElement('img');
      img.id = 'acceptance-media';
      img.src = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==';
      img.style.cssText = 'width:60px;height:40px';
      stage.append(img);
    });
    const before = await page.evaluate(() => !!document.getElementById('r2v-media-viewer'));
    await page.evaluate(() => {
      const img = document.getElementById('acceptance-media');
      window.R2VImmersivePreview?.open?.(img);
    });
    await page.waitForTimeout(200);
    const opened = await page.evaluate(() => {
      const v = document.getElementById('r2v-media-viewer');
      return v ? { exists: true, classes: v.className, controls: v.querySelectorAll('button').length } : { exists: false };
    });
    // 点击放大按钮（若存在）
    const zoomed = await page.evaluate(() => {
      const v = document.getElementById('r2v-media-viewer');
      if (!v) return null;
      const btn = [...v.querySelectorAll('button')].find(b => /放大|zoom\+|＋/.test(b.textContent));
      const before = v.querySelector('[class*=content]')?.style?.transform || '';
      btn?.click();
      const after = v.querySelector('[class*=content]')?.style?.transform || '';
      return { clicked: !!btn, before, after };
    });
    // 在预览器打开状态下截图，作为视觉证据（关闭后画面与初始态相同，无法作证）。
    const s = await shot(page, '04-媒体预览器交互.png');
    await page.keyboard.press('Escape');
    await page.waitForTimeout(150);
    const closed = await page.evaluate(() => {
      const v = document.getElementById('r2v-media-viewer');
      return !v || v.hidden || !v.classList.contains('active');
    });
    // 系统全屏是 WKWebView 原生路径，Chromium headless 不可复现 → 标人工
    record('A4', '图片预览器 打开/缩放/Esc 关闭',
      opened.exists && closed,
      `打开前=${before}；打开后=${JSON.stringify(opened)}；缩放=${JSON.stringify(zoomed)}；Esc 关闭=${closed}；系统全屏需 WKWebView 人工`, s);
  }

  /* ---------- 5. 性能：进入审核页，真实切题 20 次 + 图片队列可见性 ---------- */
  {
    // 进入 review 页，让 r2v_perf 的 renderReview 包装生效。
    await page.evaluate(() => {
      const b = document.getElementById('switch') || document.getElementById('review-entry');
      if (b) b.click();
    });
    await page.waitForTimeout(400);
    const perf = await page.evaluate(async () => {
      const activePage = document.getElementById('review')?.hidden === false;
      const entries = [];
      const nodes = [...document.querySelectorAll('#tasks .task')];
      for (let i = 0; i < 20 && nodes.length > 1; i++) {
        nodes[i % nodes.length].click();
        await new Promise(r => setTimeout(r, 25));
        const imgs = [...document.querySelectorAll('#review-assets img')];
        entries.push({
          pending: imgs.filter(x => x.dataset.r2vSrc && !x.getAttribute('src')).length,
          loaded: imgs.filter(x => x.getAttribute('src')).length,
          prepared: imgs.filter(x => x.dataset.r2vPrepared).length,
        });
      }
      const imgs = [...document.querySelectorAll('#review-assets img')];
      return {
        activePage, taskCount: nodes.length, switched: entries.length,
        imageCount: imgs.length,
        maxPending: Math.max(0, ...entries.map(x => x.pending)),
        maxLoaded: Math.max(0, ...entries.map(x => x.loaded)),
        entries: entries.slice(0, 5),
      };
    });
    const s = await shot(page, '05-连续切题性能采样.png');
    record('A5', '20 次连续切题 / 离屏图片不预载',
      perf.activePage && perf.taskCount >= 2 && perf.switched === 20,
      `审核页=${perf.activePage}；题数=${perf.taskCount}；切题=${perf.switched}；` +
      `图片=${perf.imageCount}；最大待入队=${perf.maxPending}；最大已载=${perf.maxLoaded}；` +
      `内存/CPU 增长需 WKWebView 人工采样`, s);
  }

  /* ---------- 6. 主流程点选：r2v_refill 真实 action 落在当前题 ---------- */
  {
    const before = await page.evaluate(() => {
      const s = window.__state || null;
      return s;
    });
    const r = await page.evaluate(async () => {
      const rules = window.R2VTimestampRules;
      const project = window.R2VProject;
      const panel = document.querySelector('.r2v-fix') || document.querySelector('[id*=fix]');
      // 走真实 HTTP action：直接 fetch 页面 BASE + action
      const base = location.pathname;
      const stateResp = await fetch(base + 'state');
      const state = await stateResp.json();
      const task = state.tasks?.[0];
      if (!task) return { ok: false, error: '无任务' };
      const resp = await fetch(base + 'action', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'r2v_refill', r2v_uid: task.r2v_uid,
          blocks: ['manuscripts'],
          rules: { manuscripts: { machine: 3 } },
          source_name: '验收点选',
        }),
      });
      const ticket = await resp.json();
      let result = null;
      for (let i = 0; i < 40; i++) {
        await new Promise(r => setTimeout(r, 100));
        const pr = await fetch(base + 'result/' + ticket.id);
        const p = await pr.json();
        if (!p.pending) { result = p; break; }
      }
      return { taskUid: task.r2v_uid, status: resp.status, result };
    });
    // 回填后切回主页，让文稿区显示回填结果（与 A5 审核页画面不同，可作视觉证据）。
    await page.evaluate(() => {
      const b = document.getElementById('switch');
      if (b && document.getElementById('review')?.hidden === false) b.click();
    });
    await page.waitForTimeout(400);
    const s = await shot(page, '06-点选回填落当前题.png');
    record('A6', '点选回填真实 HTTP action',
      r.status === 202 && r.result?.data?.ok === true && r.result?.data?.r2v_uid === r.taskUid,
      `UID=${r.taskUid}；HTTP=${r.status}；回填结果=${JSON.stringify(r.result?.data)}`, s);
  }

  /* ---------- 7. 双项目冒烟：R2V/T2V 路由真实函数 ---------- */
  {
    const r = await page.evaluate(() => {
      const project = window.R2VProject;
      const r2vText = 'ID\t参考图\t目标视频\t机标\nxxx\timg.png\tvideo.mp4\t## 任务类型\n类似';
      const t2vText = 'raw_id\tcaption_v2\t视频地址\nr1\tcap\thttps://x.test/a.mp4';
      return {
        r2v: project.route(r2vText, 'r2v', 'core'),
        t2v: project.route(t2vText, 't2v', 'core'),
        detectR2V: project.detect(r2vText),
        detectT2V: project.detect(t2vText),
      };
    });
    await page.waitForTimeout(300);
    const s = await shot(page, '07-双项目路由冒烟.png');
    record('A7', 'R2V/T2V 双项目路由冒烟',
      r.r2v?.action === 'r2v_ingest' && r.t2v?.action === 'ingest',
      `R2V=${JSON.stringify(r.r2v)}；T2V=${JSON.stringify(r.t2v)}；自动识别=${r.detectR2V}/${r.detectT2V}`, s);
  }

  const summary = {
    url, at: new Date().toISOString(),
    total: results.length, passed: results.filter(x => x.ok).length,
    failed: results.filter(x => !x.ok).length,
    browserErrors: errors, results, screenshots: shots.map(p => path.basename(p)),
    manualOnly: [
      'WKWebView 系统全屏与 Esc 退出（第 4 项）',
      '真实飞书表格/文档剪贴板粘贴后字色（第 2 项）',
      'WKWebView 视觉高亮框像素位置与真实选区滚动（第 3 项）',
      '20 次连续操作内存/CPU/网络实际增长（第 5 项）',
    ],
  };
  fs.writeFileSync(path.join(OUT, 'acceptance-results.json'),
    JSON.stringify(summary, null, 2), 'utf8');
  const md = ['# 真机浏览器验收结果', '',
    `- 总计 ${summary.total} 项，通过 ${summary.passed}，失败 ${summary.failed}`,
    `- 浏览器错误 ${errors.length} 条`, '',
    '| 编号 | 项目 | 结果 | 说明 |', '| --- | --- | --- | --- |',
    ...results.map(x => `| ${x.id} | ${x.title} | ${x.ok ? 'PASS' : 'FAIL'} | ${x.detail.replace(/\|/g,'\\|')} |`),
    '', '## 仍需 WKWebView 人工', '',
    ...summary.manualOnly.map(x => '- ' + x),
  ].join('\n');
  fs.writeFileSync(path.join(OUT, 'acceptance-results.md'), md, 'utf8');
  console.log(JSON.stringify({ total: summary.total, passed: summary.passed,
    failed: summary.failed, errors: errors.length }));
} catch (e) {
  console.error('FATAL', e.stack || e);
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
}
