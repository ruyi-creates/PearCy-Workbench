import json, pathlib, textwrap

PRE = r"""
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const doc=document;
const waitFor=async(fn,limit)=>{const end=Date.now()+(limit||12000);
 while(Date.now()<end){let v=null;try{v=fn();}catch(_){v=null;}
 if(v)return v;await wait(150);}return null;};
const diagReady=()=>waitFor(()=>{const d=R2VProofread&&R2VProofread.diagnosis;
 return d&&d.findings&&d.findings.length?d:null;});
const areaOf=sec=>doc.querySelector('.sec-input[data-sec="'+sec+'"]');
const selectionText=()=>{const s=getSelection();return s?String(s):'';};
const activeSec=()=>doc.activeElement&&doc.activeElement.dataset?doc.activeElement.dataset.sec||null:null;
const findFinding=rules=>(((window.R2VProofread&&R2VProofread.findings)||[])).filter(f=>rules.indexOf(f.rule_id)>=0);
const tokenRect=(area,token)=>{const flat=R2VRichText.read(area);const at=flat.text.indexOf(token);
 if(at<0)return null;const seg=(flat.segments||[]).find(s=>s.node&&at>=s.start&&at<s.end);
 if(!seg)return null;const r=doc.createRange();
 r.setStart(seg.node,Math.min(seg.node.nodeValue.length,at-seg.start));
 r.setEnd(seg.node,Math.min(seg.node.nodeValue.length,at-seg.start+token.length));
 area.scrollIntoView({block:'center'});
 const box=r.getBoundingClientRect();
 return {x:box.left+box.width/2,y:box.top+box.height/2,range:r};};
const caretTo=(area,offset)=>{const flat=R2VRichText.read(area);
 const seg=(flat.segments||[]).find(s=>s.node&&offset>=s.start&&offset<=s.end);
 if(!seg)return null;const r=doc.createRange();
 r.setStart(seg.node,Math.min(seg.node.nodeValue.length,offset-seg.start));r.collapse(true);
 area.focus({preventScroll:true});
 const sel=getSelection();sel.removeAllRanges();sel.addRange(r);return r;};
"""

steps = []

def add(name, body):
    steps.append({"name": name, "js": textwrap.dedent(PRE).strip() + "\n" + textwrap.dedent(body).strip()})

add("gate-01-boot-seeded-task", r"""
await wait(2500);
const t=r2vTask&&r2vTask();
const cols=[...doc.querySelectorAll('#sections-doc .sec-input[data-sec]')].map(a=>a.dataset.sec);
return {sample:t&&t.sample,project:t&&t.project,assets:t&&t.assets&&t.assets.length,cols,
  cards:doc.querySelectorAll('.task').length,
  pass:typeof r2vTask==='function'&&t&&t.sample==='GATE-T2V-01'&&cols.length===6};
""")

add("gate-01b-enter-review-with-real-click", r"""
const sw=doc.getElementById('switch');
if(!sw)return {pass:false,reason:'no switch button'};
sw.click();await wait(1500);
const tab=doc.querySelector('#review-tabs [data-doc="sections"]');
const tabClicked=!!tab;
if(tab){tab.click();await wait(1500);}
const visible=[...doc.querySelectorAll('#sections-doc .sec-input[data-sec]')].map(a=>{
  const b=a.getBoundingClientRect();
  return {sec:a.dataset.sec,w:Math.round(b.width),h:Math.round(b.height),y:Math.round(b.top)};});
const ready=await diagReady();
return {page:doc.getElementById('review')?.hidden?'home':'review',tabClicked,
  mode:(typeof r2vDocMode==='function')?r2vDocMode():null,visible,
  findings:((ready||{}).findings||[]).length,
  pass:visible.length===6&&visible.every(v=>v.w>0&&v.h>0)};
""")

add("gate-02-boot-diagnosis-without-click", r"""
const diag=(await diagReady())||{};
const countText=doc.getElementById('pf-count')?.textContent||'';
const rules=(diag.findings||[]).map(f=>f.rule_id);
return {countText,docVersion:diag.doc_version,rules:rules.slice(0,24),total:rules.length,
  hasUndef:rules.indexOf('PF-NUM-UNDEF')>=0,hasPrecision:rules.indexOf('PF-TIME-PRECISION')>=0,
  pass:rules.length>0&&rules.indexOf('PF-NUM-UNDEF')>=0&&rules.indexOf('PF-TIME-PRECISION')>=0};
""")

add("gate-03-next-finding-selects-text", r"""
await diagReady();
doc.getElementById('pf-next').click();await wait(700);
const first={sel:selectionText(),sec:activeSec()};
doc.getElementById('pf-next').click();await wait(700);
const second={sel:selectionText(),sec:activeSec()};
return {first,second,pass:first.sel.length>0&&second.sel.length>0};
""")

add("gate-04-edit-recomputes", r"""
const area=areaOf('自然指令');
await diagReady();
const before=(R2VProofread.diagnosis||{}).doc_version;
const length=R2VRichText.read(area).text.length;
caretTo(area,length);
doc.execCommand('insertText',false,'（改）');
const changed=await waitFor(()=>{const d=R2VProofread.diagnosis;
  return d&&d.doc_version&&d.doc_version!==before?d:null;});
const text=R2VRichText.read(area).text;
return {before,after:(changed||{}).doc_version,text,
  pass:!!(changed&&changed.doc_version)&&text.indexOf('（改）')>=0};
""")

add("gate-05-color-run-survives-rediagnose", r"""
const area=areaOf('自然指令');
const rect=tokenRect(area,'<主体1>');
if(!rect)return {pass:false,reason:'token rect missing'};
const sel=getSelection();sel.removeAllRanges();sel.addRange(rect.range);
const toggle=doc.getElementById('section-color-toggle');
if(!toggle)return {pass:false,reason:'no color toolbar'};
toggle.click();await wait(300);
const button=doc.querySelector('#section-color-palette .ink-presets button[data-color="red"]');
if(!button)return {pass:false,reason:'no red preset'};
button.click();await wait(800);
const colored=R2VRichText.read(area);
const coloredRuns=colored.runs.filter(r=>r.color!=='black').map(r=>({t:r.text,c:r.color}));
doc.getElementById('pf-next').click();await wait(700);
const after=R2VRichText.read(area);
const afterRuns=after.runs.filter(r=>r.color!=='black').map(r=>({t:r.text,c:r.color}));
const layers=doc.querySelectorAll('[data-pf-layer]').length;
return {coloredRuns,afterRuns,layers,textSame:colored.text===after.text,
  pass:coloredRuns.length>0&&JSON.stringify(coloredRuns)===JSON.stringify(afterRuns)&&layers>0};
""")

add("gate-06-column-copy-guard", r"""
await diagReady();
const card=doc.querySelector('.sec-card[data-sec="自然指令"]');
const copy=card&&card.querySelector('.sec-copy');
if(!copy)return {pass:false,reason:'no column copy button'};
copy.click();await wait(800);
const note=doc.querySelector('.pf-preflight-note')?.textContent||'';
const visible=!!doc.querySelector('.pf-preflight-note');
doc.getElementById('pf-back')?.click();await wait(400);
const layer=doc.getElementById('dialog-layer');
const closed=!layer||layer.hidden;
return {note,visible,closed,pass:visible&&note.indexOf('当前格')>=0&&closed};
""")

add("gate-07-whole-doc-copy-scope", r"""
await diagReady();
const main=doc.getElementById('copy-sections-main')||doc.getElementById('copy-sections');
if(!main)return {pass:false,reason:'no whole-doc copy button'};
main.click();await wait(800);
const note=doc.querySelector('.pf-preflight-note')?.textContent||'';
const visible=!!doc.querySelector('.pf-preflight-note');
doc.getElementById('pf-back')?.click();await wait(400);
return {note,visible,pass:visible&&note.indexOf('整篇全部字段')>=0};
""")

add("gate-08-hover-real-point", r"""
const area=areaOf('自然指令');
const hover=async token=>{const rect=tokenRect(area,token);
  if(!rect)return {error:'no rect '+token};
  area.dispatchEvent(new PointerEvent('pointermove',{clientX:rect.x,clientY:rect.y,bubbles:true}));
  await wait(400);return {text:doc.querySelector('.pf-hover')?.textContent||''};};
const asset=await hover('<图片1>');
const missing=await hover('<图片3>');
return {asset,missing,
  pass:(asset.text||'').indexOf('图片1')>=0&&(missing.text||'').indexOf('不在当前题素材清单')>=0};
""")

add("gate-09-click-number-jumps", r"""
const area=areaOf('自然指令');
const rect=tokenRect(area,'<主体1>');
if(!rect)return {pass:false,reason:'no rect'};
area.dispatchEvent(new MouseEvent('click',{clientX:rect.x,clientY:rect.y,bubbles:true}));
await wait(700);
return {sel:selectionText(),sec:activeSec(),pass:selectionText()==='<主体1>'&&activeSec()==='主体'};
""")

add("gate-10-pairs-toggle", r"""
const button=doc.getElementById('pf-pairs-toggle');
if(!button)return {pass:false,reason:'no pairs button'};
const first=button.textContent;
button.click();await wait(300);
const second=button.textContent;
button.click();await wait(300);
const third=button.textContent;
return {first,second,third,pass:first!==second&&first===third};
""")

add("gate-11-master-toggle", r"""
await diagReady();
const layer=doc.querySelector('[data-pf-layer]');
if(!layer)return {pass:false,reason:'no overlay layer'};
const on=getComputedStyle(layer).display;
doc.getElementById('pf-toggle').click();await wait(500);
const offBody=doc.body.classList.contains('pf-marks-off');
const off=getComputedStyle(layer).display;
doc.getElementById('pf-toggle').click();await wait(500);
const back=getComputedStyle(layer).display;
return {on,off,back,offBody,pass:on!=='none'&&off==='none'&&offBody&&back!=='none'};
""")

add("gate-12-length-badge-after-long-text", r"""
const area=areaOf('主体');
const long='<主体1>：'+'短发青年站在门口看向镜头。'.repeat(24);
R2VRichText.write(area,long,[{text:long,color:'black'}]);
area.dispatchEvent(new Event('input',{bubbles:true}));
const over=await waitFor(()=>{const b=doc.querySelector('.pf-length-badge.pf-over');return b?b:null;},9000);
const badges=[...doc.querySelectorAll('.pf-length-badge')].map(b=>b.textContent);
return {textLength:R2VRichText.read(area).text.length,badges,
  overBadge:over?over.textContent:'',
  pass:!!over&&badges.length>0};
""")

add("gate-13-rule-manager-toggle", r"""
await diagReady();
doc.getElementById('pf-rules').click();await wait(1000);
const box=doc.querySelector('input[data-builtin-id="PF-NUM-UNDEF"]');
if(!box)return {pass:false,reason:'no builtin checkbox',
  dialog:!!doc.querySelector('input[type=checkbox][data-builtin-id]')};
const beforeOn=box.checked;
box.checked=false;box.dispatchEvent(new Event('change',{bubbles:true}));await wait(1000);
const hidden=findFinding(['PF-NUM-UNDEF']).length===0;
box.checked=true;box.dispatchEvent(new Event('change',{bubbles:true}));await wait(1000);
const restored=findFinding(['PF-NUM-UNDEF']).length>0;
return {beforeOn,hidden,restored,pass:beforeOn&&hidden&&restored};
""")

add("gate-14-switch-guard-keeps-data", r"""
const toHome=async()=>{for(let i=0;i<3;i++){if(!doc.getElementById('home').hidden)return true;
  doc.getElementById('switch').click();await wait(900);}return !doc.getElementById('home').hidden;};
const home=await toHome();
const card=await waitFor(()=>{const list=[...doc.querySelectorAll('.task')]
  .filter(c=>c.getBoundingClientRect().width>0);
  return list.find(c=>c.textContent.indexOf('GATE-R2V-01')>=0)||null;},6000);
if(!card)return {pass:false,reason:'no visible G02 card',home};
const before=(r2vTask&&r2vTask&&r2vTask())?.sample||null;
card.click();await wait(1800);
const t=r2vTask&&r2vTask();
const toast=doc.getElementById('toast')?.textContent||'';
const guarded=toast.indexOf('已阻止切题')>=0||toast.indexOf('未保存')>=0;
const switched=t&&t.sample==='GATE-R2V-01';
return {before,sample:t&&t.sample,toast,home,guarded,switched,
  pass:!!t&&(guarded?t.sample===before:switched)};
""")

out = pathlib.Path(__file__).with_name('qa-4.9.0-gate-release.json')
out.write_text(json.dumps(steps, ensure_ascii=False, indent=1), encoding='utf-8')
print('steps', len(steps), out)
