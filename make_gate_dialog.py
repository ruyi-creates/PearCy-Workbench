"""打包入口门禁：Webview 原生目录选择（复检 P1-1）。"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

PRE = r"""
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const doc=document;
const waitFor=async(fn,limit)=>{const end=Date.now()+(limit||10000);
 while(Date.now()<end){let v=null;try{v=fn();}catch(_){v=null;}
 if(v)return v;await wait(150);}return null;};
const toastChanged=old=>waitFor(()=>{const t=doc.getElementById('toast')?.textContent||'';
  return t&&t!==old?t:null;},10000)||'';
"""

steps_choose = [
    ("dialog-01-choose-dir-via-webview", r"""
const toast=doc.getElementById('toast');
const old=toast?.textContent||'';
const button=doc.querySelector('[data-action="choose_dir"]');
if(!button)return {pass:false,reason:'no choose_dir button'};
const before=performance.now();
button.click();
const text=await waitFor(()=>{const t=doc.getElementById('toast')?.textContent||'';
  return /下载目录已更新|已取消选择|不支持目录选择|操作未完成/.test(t)?t:null;},10000)||'';
return {text,elapsedMs:Math.round(performance.now()-before),
  pass:text.indexOf('下载目录已更新')>=0};
"""),
]

steps_open = [
    ("dialog-02-open-batch-via-webview", r"""
const toast=doc.getElementById('toast');
const old=toast?.textContent||'';
const button=doc.querySelector('[data-action="open_batch"]');
if(!button)return {pass:false,reason:'no open_batch button'};
const before=performance.now();
button.click();
const text=await waitFor(()=>{const t=doc.getElementById('toast')?.textContent||'';
  return /已打开所选批次|已取消选择|不支持目录选择|操作未完成/.test(t)?t:null;},10000)||'';
const t=r2vTask&&r2vTask();
return {text,sample:t&&t.sample,project:t&&t.project,
  elapsedMs:Math.round(performance.now()-before),
  pass:text.indexOf('已打开所选批次')>=0&&!!t};
"""),
]

for filename, steps in (
    ('gate-4.9.0-choose-dir.json', steps_choose),
    ('gate-4.9.0-open-batch.json', steps_open),
):
    plan = [{'name': name, 'js': PRE + js} for name, js in steps]
    out = HERE / filename
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding='utf-8')
    print(filename, len(plan))
