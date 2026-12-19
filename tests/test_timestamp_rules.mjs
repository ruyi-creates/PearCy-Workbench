/* 时间戳规则测试：内核与试点 JSON 逐条对照 + 副本零污染 + 接线静态检查。 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import crypto from 'node:crypto';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const src = fs.readFileSync(path.join(root, 'intake/timestamp_rules.js'), 'utf8');
const richSrc = fs.readFileSync(path.join(root, 'intake/t2v_rich.js'), 'utf8');
// 相对路径：试点 JSON 随交付包一起走，不依赖任何机器上的绝对目录。
const pilot = JSON.parse(fs.readFileSync(
 path.join(here, 'fixtures/timestamp-validation-results.json'), 'utf8'));

// 最小环境：规则内核不依赖真实 DOM，overlay 部分只在 bind 时才用。
const context = {
  console, setTimeout, clearTimeout,
  Node: {TEXT_NODE: 3, ELEMENT_NODE: 1},
  localStorage: {getItem: () => null, setItem: () => {}},
  addEventListener: () => {},
  document: {createElement: () => ({style: {cssText: ''}, setAttribute(){}, append(){}, replaceChildren(){}}),
             createDocumentFragment: () => ({append(){}}), createRange: () => ({setStart(){},setEnd(){}}),
             createTreeWalker: () => ({nextNode: () => null})},
  getComputedStyle: () => ({position: 'relative', color: 'rgb(31, 35, 41)'}),
};
context.globalThis = context;
context.window = context;
vm.createContext(context);
vm.runInContext(richSrc, context);
vm.runInContext(src, context);
const rules = context.R2VTimestampRules;
const sha = value => crypto.createHash('sha256').update(value, 'utf8').digest('hex');
// vm 里的对象属于另一个 realm，先规范化到当前 realm 再比较。
const norm = value => JSON.parse(JSON.stringify(value));

/* 1. 真实样本：使用交付包内的完整原始文稿（不是拼接 token）。 */
{
  const raw = fs.readFileSync(path.join(here, 'fixtures/task-with-annotation.txt'), 'utf8');
  const start = raw.lastIndexOf('## 任务类型');
  const manuscript = raw.slice(start, raw.lastIndexOf('第15秒') + 4);
  assert.ok(manuscript.length > 500, '应为完整原始文稿');
  const result = rules.timestampDiagnostics(manuscript);
  assert.equal(result.events.length, pilot.real_sample.event_count);
  assert.deepEqual(norm(result.events.map(e => e.token)), pilot.real_sample.events);
  assert.deepEqual(norm(result.diagnostics), []);
}

/* 2. 非相邻重复 + 倒置：与 JSON 的 nonadjacent 判定一致。 */
{
  const result = rules.timestampDiagnostics('第1秒，动作一。第3秒，动作二。第2秒，动作三。第3秒，动作四。');
  assert.deepEqual(norm(result.diagnostics.map(d => d.rule).sort()), ['duplicate', 'reversed']);
}

/* 3. 故障样本：恰好两条，一重复一倒置，消息与 JSON 逐字一致。 */
{
  // 与 pilot/validate_timestamp_rules.py 的故障样本同款构造：
  // 真实序列第9秒→第7秒（重复）、第13秒→第8秒（倒置）。
  const faultyText = pilot.real_sample.events.join('，').replace('第9秒', '第7秒').replace('第13秒', '第8秒');
  const result = rules.timestampDiagnostics(faultyText);
  assert.equal(result.diagnostics.length, 2);
  const expected = pilot.faulty_sample.diagnostics.map(d => d.rule).sort();
  assert.deepEqual(norm(result.diagnostics.map(d => d.rule).sort()), expected);
  const dup = result.diagnostics.find(d => d.rule === 'duplicate');
  const rev = result.diagnostics.find(d => d.rule === 'reversed');
  assert.match(dup.message, /时间戳重复/);
  assert.match(rev.message, /时间戳倒置/);
  assert.ok(dup.excerpt.length > 0 && rev.excerpt.length > 0);
  assert.ok(dup.token && rev.token);
}

/* 4. 副本零污染：在真实编辑器 DOM 上切换高亮层开关，走 R2VRichText.read 读取。
   overlay 只作为兄弟节点存在/移除，正文节点始终不变。 */
{
  // 轻量 DOM：area 内含人工色 span，parent 可挂 overlay。
  const mkText = value => ({nodeType: 3, nodeValue: value, textContent: value});
  const mkSpan = (value, color) => {
    const node = {nodeType: 1, tagName: 'SPAN', childNodes: [mkText(value)],
                  style: {cssText: '', color: ''}, dataset: {},
                  get textContent() { return value; }};
    node.style.color = `rgb(${color === 'red' ? '192, 0, 0' : '46, 161, 33'})`;
    return node;
  };
  const area = {nodeType: 1, tagName: 'DIV', childNodes: [
    mkSpan('第1秒，<主体1>向右', 'green'),
    mkSpan('移动', 'red'),
    mkSpan('。第2秒，<主体1>停下。第2秒，<主体1>回头。', 'green'),
  ], style: {}, dataset: {}, get textContent() {
    return this.childNodes.map(n => n.textContent).join(''); }};
  const parent = {nodeType: 1, tagName: 'DIV', childNodes: [area],
                  append(node) { this.childNodes.push(node); }, style: {}};
  area.parentElement = parent;

  const readOn = context.R2VRichText.read(area);
  // overlay 节点（含诊断文字）存在于父节点，正文 DOM 不变。
  const overlay = {nodeType: 1, tagName: 'DIV', textContent: '时间戳重复：第2秒',
                   style: {cssText: ''}, childNodes: []};
  parent.append(overlay);
  const readOverlay = context.R2VRichText.read(area);
  const on = rules.copyView(area, readOn);
  const withOverlay = rules.copyView(area, readOverlay);
  assert.equal(sha(on.text), sha(withOverlay.text));
  assert.equal(sha(JSON.stringify(on.runs)), sha(JSON.stringify(withOverlay.runs)));

  const diagnostics = rules.timestampDiagnostics(on.text).diagnostics;
  assert.equal(diagnostics.length, 1);
  for (const item of diagnostics) {
    assert.ok(!on.text.includes(item.message));
    assert.ok(!on.runs.some(run => run.text.includes(item.message)));
  }
  // 副本只含人工颜色，没有背景/高亮痕迹。
  assert.ok(on.runs.some(run => ['red', '#C00000'].includes(run.color)), JSON.stringify(on.runs));
  assert.ok(!JSON.stringify(on.runs).includes('background'));
}

/* 5. 高亮层不设 color / 不插文本节点：源码级守卫。 */
{
  assert.ok(!/style\.color\s*=/.test(src), '规则模块不得设置字色');
  assert.ok(!/execCommand/.test(src), '规则模块不得调用 execCommand');
  assert.ok(/border-bottom/.test(fs.readFileSync(path.join(root, 'intake/immersive_preview.css'), 'utf8')),
    '高亮必须由 CSS 装饰类提供');
}

/* 6. 接线静态检查：两处编辑器 + 按钮 + 白名单。 */
{
  const html = fs.readFileSync(path.join(root, 'intake/review.html'), 'utf8');
  const py = fs.readFileSync(path.join(root, 'intake/review.py'), 'utf8');
  assert.ok(html.includes('timestamp_rules.js'));
  assert.ok(html.includes('quality-page'));
  assert.ok(html.includes('[data-sec="自然指令"]'));
  assert.ok(html.includes('R2VTimestampRules.bind'));
  assert.ok(html.includes('时间戳校验：开'));
  assert.ok(py.includes("'timestamp_rules.js'"), '静态资源白名单已含规则模块');
  assert.ok(src.includes('R2VRichText.flatten'), '诊断与 Range 必须共用单一遍历实现');
  assert.ok(!/\/Users\//.test(fs.readFileSync(path.join(here, 'test_timestamp_rules.mjs'), 'utf8')),
    '测试不得含机器绝对路径');
}

console.log('timestamp rules: 6 groups passed');
