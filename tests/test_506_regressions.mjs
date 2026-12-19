// v5.0.6 回归测试：带色粘贴保换行/空行/飞书表、符号补全与 IME、选区与音量契约。
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const richSrc = fs.readFileSync(new URL('../intake/t2v_rich.js', import.meta.url), 'utf8');
const htmlSrc = fs.readFileSync(new URL('../intake/review.html', import.meta.url), 'utf8');
const clientSrc = fs.readFileSync(new URL('../intake/client.js', import.meta.url), 'utf8');

function decodeEntities(str) {
  return str
    .replace(/&nbsp;/g, '\u00a0')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, '&');
}

function parseTinyHtml(html) {
  const root = makeEl('DIV');
  const stack = [root];
  const voidTags = new Set(['BR', 'HR', 'META', 'IMG', 'INPUT']);
  const tokenRe = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9]+)\s*>|<([a-zA-Z0-9]+)([^>]*?)(\/?)>|([^<]+)/g;
  let m;
  while ((m = tokenRe.exec(html))) {
    const parent = stack[stack.length - 1];
    if (m[1]) {
      const closing = m[1].toUpperCase();
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tagName === closing) { stack.length = i; break; }
      }
    } else if (m[2]) {
      const tag = m[2].toUpperCase();
      const el = makeEl(tag);
      const attrStr = m[3] || '';
      const attrRe = /([a-zA-Z0-9:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/g;
      let a;
      while ((a = attrRe.exec(attrStr))) {
        const name = a[1].toLowerCase();
        const val = decodeEntities(a[2] ?? a[3] ?? a[4] ?? '');
        el.setAttribute(name, val);
      }
      parent.appendChild(el);
      if (!m[4] && !voidTags.has(tag)) stack.push(el);
    } else if (m[5]) {
      parent.appendChild({ nodeType: 3, nodeValue: decodeEntities(m[5]), parentNode: parent, parentElement: parent });
    }
  }
  return root.childNodes;
}

function makeEl(tagName) {
  const attrs = new Map();
  const style = {};
  const dataset = {};
  const el = {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    childNodes: [],
    parentNode: null,
    parentElement: null,
    style,
    dataset,
    isConnected: true,
    setAttribute(name, value) {
      const key = name.toLowerCase();
      attrs.set(key, String(value));
      if (key === 'style') {
        for (const part of String(value).split(';')) {
          const [k, ...rest] = part.split(':');
          if (!k || !rest.length) continue;
          const prop = k.trim().toLowerCase().replace(/-([a-z])/g, (_, c) => c.toUpperCase());
          style[prop] = rest.join(':').trim();
        }
      } else if (key.startsWith('data-')) {
        const dKey = key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        dataset[dKey] = String(value);
      } else if (key === 'color') {
        el.color = String(value);
      }
    },
    getAttribute(name) { return attrs.has(name.toLowerCase()) ? attrs.get(name.toLowerCase()) : null; },
    appendChild(child) {
      child.parentNode = el;
      if (child.nodeType === 1) child.parentElement = el;
      el.childNodes.push(child);
      return child;
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = node => {
        for (const c of node.childNodes || []) {
          if (c.nodeType !== 1) continue;
          if (sel === 'td[data-sheet-value]' && c.tagName === 'TD' && attrsOf(c).has('data-sheet-value')) out.push(c);
          else if (sel === 'font[color]' && c.tagName === 'FONT' && attrsOf(c).has('color')) out.push(c);
          else if (sel === 'tr' && c.tagName === 'TR') out.push(c);
          else if (sel === 'td, th' && (c.tagName === 'TD' || c.tagName === 'TH')) out.push(c);
          else if (sel === '[data-sheet-value]' && attrsOf(c).has('data-sheet-value')) out.push(c);
          walk(c);
        }
      };
      walk(el);
      return out;
    },
    closest(sel) {
      const want = sel.toUpperCase();
      let cur = el;
      while (cur) {
        if (cur.tagName === want) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) { return el.querySelectorAll(sel)[0] || null; },
    get textContent() {
      return el.childNodes.map(c => (c.nodeType === 3 ? c.nodeValue : c.textContent)).join('');
    },
    set innerHTML(val) {
      el.childNodes = [];
      for (const n of parseTinyHtml(String(val))) el.appendChild(n);
    },
    get innerHTML() { return ''; },
    _attrs: attrs,
  };
  return el;
}
const attrsOf = el => el._attrs;

const document = {
  activeElement: null,
  createElement(tag) { return makeEl(tag); },
  createTextNode(v) { return { nodeType: 3, nodeValue: v }; },
  addEventListener() {},
  getElementById() { return null; },
  querySelectorAll() { return []; },
};
const ctx = {
  console, document, queueMicrotask,
  window: { getSelection: () => ({ rangeCount: 0, isCollapsed: true }), addEventListener() {} },
  Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
  DOMParser: class {
    parseFromString(html) {
      const body = makeEl('BODY');
      body.innerHTML = html;
      return { body, querySelectorAll: sel => body.querySelectorAll(sel) };
    }
  },
  localStorage: { getItem: () => null, setItem() {} },
  Event: class { constructor(t) { this.type = t; } },
};
ctx.globalThis = ctx;
vm.runInNewContext(richSrc, ctx);
const rich = ctx.R2VRichText;

// 1. 多段带色 HTML + 空行 + 标题/列表保留换行与颜色
{
  const html = '<p><span style="color:#D83931">第一段</span></p><p><br></p><h2>标题</h2><ul><li><span style="color:#245BDB">条目</span></li></ul>';
  const runs = rich.parseClipboardRuns(html, '第一段\n\n标题\n条目');
  const text = runs.map(r => r.text).join('');
  assert.equal(text, '第一段\n\n标题\n条目');
  assert.ok(runs.some(r => r.text.includes('第一段') && r.color === 'red'));
  assert.ok(runs.some(r => r.text.includes('条目') && r.color === 'blue'));
}

// 2. 飞书表格 data-sheet-value（数组与 richText 对象）+ 多单元格
{
  const cell1 = JSON.stringify({ richText: [{ text: '甲', fontColor: '#D83931' }, { text: '\n乙', fontColor: '#2EA121' }] }).replace(/"/g, '&quot;');
  const cell2 = JSON.stringify([{ text: '丙', style: { foreColor: '#245BDB' } }]).replace(/"/g, '&quot;');
  const html = `<table><tr><td data-sheet-value="${cell1}">甲\n乙</td><td data-sheet-value="${cell2}">丙</td></tr></table>`;
  const runs = rich.parseClipboardRuns(html, '甲\n乙\t丙');
  assert.equal(runs.map(r => r.text).join(''), '甲\n乙\t丙');
  assert.ok(runs.some(r => r.text.includes('甲') && r.color === 'red'));
  assert.ok(runs.some(r => r.text.includes('乙') && r.color === 'green'));
  assert.ok(runs.some(r => r.text.includes('丙') && r.color === 'blue'));
}

// 3. runsToEditableHtml 将 <br> 放到 <span> 外侧（兼容 WKWebView execCommand）
{
  const out = rich.runsToEditableHtml([
    { text: '行1\n\n行2', color: 'red' },
    { text: '尾', color: 'blue' },
  ]);
  assert.ok(!/<span[^>]*>[^<]*<br>[^<]*<\/span>/.test(out.replace(/<span data-section-color="black"><br><\/span>$/, '')));
  assert.match(out, /<br><br>/);
}

// 4. alignRunsToPlainText 以纯文本换行为权威基准投影颜色
{
  const runs = rich.alignRunsToPlainText(
    [{ text: '你好世界', color: 'red' }],
    '你好\n\n世界'
  );
  assert.equal(runs.map(r => r.text).join(''), '你好\n\n世界');
  assert.ok(runs.some(r => r.text.includes('你好') && r.color === 'red'));
  assert.ok(runs.some(r => r.text.includes('世界') && r.color === 'red'));
}

// 5. tokenEdits / protectedText：方括号不阻断、上一行未闭合括号不阻断、全角与紧邻秒数
{
  const sample = '【提示】主体1和图片 2，3s视频1，＜场景１＞';
  const edits = rich.tokenEdits(sample, rich.protectedText(sample, false));
  let out = sample;
  for (let i = edits.length - 1; i >= 0; i--) {
    out = out.slice(0, edits[i].start) + edits[i].text + out.slice(edits[i].end);
  }
  assert.equal(out, '【提示】<主体1>和<图片2>，3s<视频1>，<场景1>');

  const multi = '第一行有未闭合(括号\n第二行主体2出场';
  const mEdits = rich.tokenEdits(multi, rich.protectedText(multi, false));
  assert.equal(mEdits.length, 1);
  assert.equal(mEdits[0].text, '<主体2>');
}

// 6. 静态契约检查：#quickPairs 3 色点（绿红蓝）前置且非 <button>、工具栏无色点、textarea 不入选区守卫、打点道内嵌无悬浮抽帧
{
  assert.ok(!/section-quick-colors/.test(richSrc), '工具栏不应再注入常用色点');
  assert.match(htmlSrc, /swatches=\[\['green','#2EA121','绿色'\],\['red','#D83931','红色'\],\['blue','#245BDB','蓝色'\]\]/);
  assert.ok(htmlSrc.indexOf("swatches=[['green'") < htmlSrc.indexOf("pop.querySelectorAll('[data-paired]')"), '3 个色点必须在 7 个符号之前');
  assert.match(htmlSrc, /dot\.className='qp-color-dot'/);
  assert.match(htmlSrc, /dot\.setAttribute\('role','button'\)/);
  assert.match(htmlSrc, /const BOX_SELECTOR = '#quality-page, #review-doc, #sections-doc \.sec-input';/);
  assert.match(htmlSrc, /freezeForContext/);
  assert.match(htmlSrc, /pc-selecting-in-box/);
  assert.match(clientSrc, /pc-volume-pop/);
  assert.match(clientSrc, /slider\.id=key\+'-volume'/);
  assert.ok(!/box\.addEventListener\('wheel'/.test(clientSrc));
  assert.ok(!/addEventListener\('pointerover'/.test(clientSrc), '打点道不应保留悬浮抽帧弹窗');
  assert.match(clientSrc, /seekTrackRow\.append\(laneRow\)/);
  assert.match(richSrc, /completeAfterComposition/);
  const mainflowSrc = fs.readFileSync(new URL('../intake/r2v_mainflow.js', import.meta.url), 'utf8');
  assert.ok(!/立即抓取三块/.test(mainflowSrc), '主按钮文案应为「立即抓取」');
}

console.log('test_506_regressions: 6 groups PASS');
