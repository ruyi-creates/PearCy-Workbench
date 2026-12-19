import json, pathlib, textwrap

PRE = r"""
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const doc=document;
const waitFor=async(fn,limit)=>{const end=Date.now()+(limit||12000);
 while(Date.now()<end){let v=null;try{v=fn();}catch(_){v=null;}
 if(v)return v;await wait(150);}return null;};
const diagReady=()=>waitFor(()=>{const d=R2VProofread&&R2VProofread.diagnosis;
 return d&&d.findings&&d.findings.length?d:null;});
const selectionText=()=>{const s=getSelection();return s?String(s):'';};
const wholeArea=()=>doc.getElementById('quality-page');
const tokenRect=(area,token)=>{const flat=R2VRichText.read(area);const at=flat.text.indexOf(token);
 if(at<0)return null;const seg=(flat.segments||[]).find(s=>s.node&&at>=s.start&&at<s.end);
 if(!seg)return null;const r=doc.createRange();
 r.setStart(seg.node,Math.min(seg.node.nodeValue.length,at-seg.start));
 r.setEnd(seg.node,Math.min(seg.node.nodeValue.length,at-seg.start+token.length));
 area.scrollIntoView({block:'center'});
 const box=r.getBoundingClientRect();
 return {x:box.left+box.width/2,y:box.top+box.height/2,range:r};};
"""

steps = []

def add(name, body):
    steps.append({"name": name, "js": textwrap.dedent(PRE).strip() + "\n" + textwrap.dedent(body).strip()})

add("r2v-01-boot", r"""
await wait(2500);
const t=r2vTask&&r2vTask();
return {sample:t&&t.sample,project:t&&t.project,cards:doc.querySelectorAll('.task').length,
  pass:!!t&&t.sample==='GATE-R2V-01'&&t.project==='r2v'};
""")

add("r2v-02-open-quality-page", r"""
doc.getElementById('switch').click();await wait(1500);
const tab=doc.querySelector('#review-tabs [data-doc="quality"]');
const tabClicked=!!tab;
if(tab){tab.click();await wait(1500);}
const area=wholeArea();
const box=area?area.getBoundingClientRect():null;
const ready=await diagReady();
return {tabClicked,mode:(typeof r2vDocMode==='function')?r2vDocMode():null,
  visible:!!(area&&!area.hidden&&box&&box.width>0),
  text:(area?R2VRichText.read(area).text:'').slice(0,60),
  findings:((ready||{}).findings||[]).map(f=>f.rule_id).slice(0,10),
  countText:doc.getElementById('pf-count')?.textContent||'',
  pass:!!(area&&!area.hidden&&box&&box.width>0)};
""")

add("r2v-03-jump-and-select", r"""
await diagReady();
doc.getElementById('pf-next').click();await wait(700);
const first={sel:selectionText()};
doc.getElementById('pf-next').click();await wait(700);
const second={sel:selectionText()};
return {first,second,pass:first.sel.length>0||second.sel.length>0};
""")

add("r2v-04-number-jump-in-whole-doc", r"""
const area=wholeArea();
const rect=tokenRect(area,'<图片1>');
if(!rect)return {pass:false,reason:'token not found'};
area.dispatchEvent(new MouseEvent('click',{clientX:rect.x,clientY:rect.y,bubbles:true}));
await wait(700);
return {sel:selectionText(),pass:selectionText().indexOf('图片1')>=0};
""")

add("r2v-05-copy-guard-and-opinion-bypass", r"""
await diagReady();
const guard={};
const mainCopy=doc.getElementById('copy-sections-main')||doc.getElementById('copy-sections-rich');
if(mainCopy){mainCopy.click();await wait(800);
  guard.dialog=!!doc.querySelector('.pf-preflight-note');
  guard.note=doc.querySelector('.pf-preflight-note')?.textContent||'';
  doc.getElementById('pf-back')?.click();await wait(400);}
const opinionTab=doc.querySelector('#review-tabs [data-doc="quality_opinion"]');
let opinion=null;
if(opinionTab){opinionTab.click();await wait(900);
  const copy=doc.getElementById('quality-copy');
  const layer=doc.getElementById('dialog-layer');
  const closedBefore=!layer||layer.hidden;
  if(copy){copy.click();await wait(900);
    opinion={mode:r2vDocMode(),closedBefore,
             guarded:!!layer&&!layer.hidden,
             toast:doc.getElementById('toast')?.textContent||''};
    doc.getElementById('pf-back')?.click();}
}
return {guard,opinion,pass:!!guard.dialog&&!!opinion&&opinion.guarded===false};
""")

out = pathlib.Path(__file__).with_name('qa-4.9.0-gate-r2v.json')
out.write_text(json.dumps(steps, ensure_ascii=False, indent=1), encoding='utf-8')
print('steps', len(steps), out)
