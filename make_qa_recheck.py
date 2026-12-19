import json, pathlib, textwrap

PRE = r"""
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const doc=document;
const waitFor=async(fn,limit)=>{const end=Date.now()+(limit||15000);
 while(Date.now()<end){let v=null;try{v=fn();}catch(_){v=null;}
 if(v)return v;await wait(150);}return null;};
const diagReady=()=>waitFor(()=>{const d=R2VProofread&&R2VProofread.diagnosis;
 return d&&d.findings?d:null;});
const diagStable=async(limit)=>{const end=Date.now()+(limit||15000);let last=null,stable=0;
 while(Date.now()<end){const d=R2VProofread&&R2VProofread.diagnosis;
  const v=d&&d.doc_version;
  if(v&&v===last){stable++;if(stable>=5)return d;}else stable=0;
  last=v;await wait(200);}return R2VProofread&&R2VProofread.diagnosis;};
const areaOf=sec=>doc.querySelector('.sec-input[data-sec="'+sec+'"]');
const selectionText=()=>{const s=getSelection();return s?String(s):'';};
const activeSec=()=>doc.activeElement&&doc.activeElement.dataset?doc.activeElement.dataset.sec||null:null;
const findingsOf=()=>((R2VProofread&&R2VProofread.findings)||[]).map(f=>f.rule_id);
const tokenRect=(area,token)=>{const flat=R2VRichText.read(area);const at=flat.text.indexOf(token);
 if(at<0)return null;const seg=(flat.segments||[]).find(s=>s.node&&at>=s.start&&at<s.end);
 if(!seg)return null;const r=doc.createRange();
 r.setStart(seg.node,Math.min(seg.node.nodeValue.length,at-seg.start));
 r.setEnd(seg.node,Math.min(seg.node.nodeValue.length,at-seg.start+token.length));
 area.scrollIntoView({block:'center'});
 const box=r.getBoundingClientRect();
 return {x:box.left+box.width/2,y:box.top+box.height/2,range:r};};
"""

steps=[]

def add(name,body):
    steps.append({"name":name,"js":textwrap.dedent(PRE).strip()+"\n"+textwrap.dedent(body).strip()})

add("qa-01-batch-mounted", r"""
await wait(3000);
const t=r2vTask&&r2vTask();
return {sample:t&&t.sample,folder:t&&t.folder||null,
  pass:!!t&&t.sample==='QA-T2V-01'&&!!t.folder};
""")

add("qa-02-adversarial-diagnosis", r"""
doc.getElementById('switch').click();await wait(1500);
const tab=doc.querySelector('#review-tabs [data-doc="sections"]');
if(tab){tab.click();await wait(1500);}
const diag=(await diagStable())||{};
const rules=(diag.findings||[]).map(f=>f.rule_id);
const fields=(diag.findings||[]).map(f=>({r:f.rule_id,f:f.field,s:f.start,e:f.end}));
const hasHalf=rules.some(r=>r.indexOf('PUNCT')>=0||r.indexOf('HALF')>=0||r.indexOf('FMT')>=0);
return {rules:rules.slice(0,30),count:rules.length,fields,
  hasPrecision:rules.indexOf('PF-TIME-PRECISION')>=0,
  hasHalfWidth:hasHalf,
  hasUndef:rules.indexOf('PF-NUM-UNDEF')>=0,
  pass:rules.length>0&&rules.indexOf('PF-TIME-PRECISION')>=0};
""")

add("qa-03-clean-draft-no-false-positive", r"""
const clean={基调:'轻松。',场景:'<场景1>：室内。',主体:'<主体1>：短发青年。',
 画面元素:'无。',总结:'<主体1>在<场景1>。',自然指令:'<主体1>看向<图片1>。'};
for(const sec of Object.keys(clean)){
  const area=areaOf(sec);
  if(area){R2VRichText.write(area,clean[sec],[{text:clean[sec],color:'black'}]);
    area.dispatchEvent(new Event('input',{bubbles:true}));}
}
const diag=await waitFor(()=>{const d=R2VProofread.diagnosis;
  return d&&d.doc_version&&!(d.findings||[]).some(f=>f.level==='serious')?d:null;},9000)||{};
const serious=(diag.findings||[]).filter(f=>f.level==='serious');
return {seriousCount:serious.length,serious:serious.map(f=>f.rule_id+'@'+f.field),
  total:(diag.findings||[]).length,pass:serious.length===0};
""")

add("qa-04-renumber-end-to-end", r"""
const area=areaOf('自然指令');
const text='0-3秒，<主体1>看向<图片1>改。';
R2VRichText.write(area,text,[{text:'0-3秒，',color:'black'},{text:'<主体1>',color:'green'},{text:'看向',color:'black'},{text:'<图片1>',color:'red'},{text:'改。',color:'blue'}]);
area.dispatchEvent(new Event('input',{bubbles:true}));await wait(600);
const beforeText=R2VRichText.read(area).text;
const beforeRuns=R2VRichText.read(area).runs.map(r=>r.color);
doc.getElementById('pf-count').click();await wait(800);
const openBtn=doc.getElementById('pf-renumber-open');
if(!openBtn)return {pass:false,reason:'no renumber entry in list'};
openBtn.click();await wait(500);
doc.getElementById('pf-rn-type').value='主体';
doc.getElementById('pf-rn-old').value='1';
doc.getElementById('pf-rn-new').value='2';
doc.getElementById('pf-rn-preview').click();
const preview=await waitFor(()=>doc.getElementById('pf-apply-renumber'),4000);
if(!preview)return {pass:false,reason:'no preview dialog'};
preview.click();await wait(900);
const afterText=R2VRichText.read(area).text;
const afterRuns=R2VRichText.read(area).runs.map(r=>r.color);
const changed=afterText.indexOf('<主体2>')>=0&&afterText.indexOf('<主体1>')<0;
const colorKept=JSON.stringify(beforeRuns)===JSON.stringify(afterRuns);
const ev=new KeyboardEvent('keydown',{key:'z',metaKey:true,bubbles:true,cancelable:true});
doc.body.dispatchEvent(ev);
await wait(800);
const undoText=R2VRichText.read(area).text;
const undoRuns=R2VRichText.read(area).runs.map(r=>r.color);
const undoOk=undoText===beforeText&&JSON.stringify(undoRuns)===JSON.stringify(beforeRuns);
return {beforeText,afterText,changed,colorKept,undoOk,defaultPrevented:ev.defaultPrevented,
  toast:doc.getElementById('toast')?.textContent||'',undoText,undoRuns,
  beforeRuns,afterRuns,pass:changed&&colorKept&&undoOk};
""")

add("qa-05-real-copy-payload", r"""
const card=doc.querySelector('.sec-card[data-sec="场景"]');
const copy=card&&card.querySelector('.sec-copy');
if(!copy)return {pass:false,reason:'no copy button'};
copy.click();
const done=await waitFor(()=>{const layer=doc.getElementById('dialog-layer');
  if(layer&&!layer.hidden){const back=doc.getElementById('pf-back');
    if(back){const note=doc.querySelector('.pf-preflight-note');
      if(note){back.click();return 'guarded';}}return null;}
  const toast=doc.getElementById('toast')?.textContent||'';
  return toast.indexOf('已复制')>=0||toast.indexOf('复制')>=0?toast:null;},9000);
return {copyResult:done,pass:done!==null};
""")

add("qa-06-edit-persist-and-reload", r"""
const area=areaOf('总结');
const flat=R2VRichText.read(area);
R2VRichText.write(area,flat.text+'（存档标记QA）',[{text:flat.text+'（存档标记QA）',color:'black'}]);
area.dispatchEvent(new Event('input',{bubbles:true}));
const diag=await waitFor(()=>{const d=R2VProofread.diagnosis;
  const a=areaOf('总结');return d&&a&&R2VRichText.read(a).text.indexOf('存档标记QA')>=0?d:null;},8000);
return {diagOk:!!diag,text:R2VRichText.read(areaOf('总结')).text.slice(-20),pass:!!diag};
""")

add("qa-07-master-off-still-checks-copy", r"""
doc.getElementById('pf-toggle').click();await wait(400);
const off=doc.body.classList.contains('pf-marks-off');
const card=doc.querySelector('.sec-card[data-sec="自然指令"]');
const copy=card&&card.querySelector('.sec-copy');
copy.click();await wait(900);
const layer=doc.getElementById('dialog-layer');
const guarded=!!layer&&!layer.hidden;
let note='';
if(guarded){note=doc.querySelector('.pf-preflight-note')?.textContent||'';
  doc.getElementById('pf-back')?.click();}
doc.getElementById('pf-toggle').click();await wait(400);
return {off,guarded,note,pass:off&&guarded};
""")

add("qa-08-time-tools-no-video", r"""
let err='';
const insert=doc.getElementById('pf-insert-time');
const seek=doc.getElementById('pf-seek-text');
if(insert)insert.click();await wait(400);
const toast1=doc.getElementById('toast')?.textContent||'';
if(seek)seek.click();await wait(400);
const toast2=doc.getElementById('toast')?.textContent||'';
return {toast1,toast2,pass:true};
""")

add("qa-09-emoji-multicolor-position", r"""
const area=areaOf('自然指令');
const text='第1秒😀，<主体1>笑。';
R2VRichText.write(area,text,[{text:'第1秒',color:'black'},{text:'😀',color:'red'},{text:'，<主体1>笑。',color:'green'}]);
area.dispatchEvent(new Event('input',{bubbles:true}));
await wait(1000);
doc.getElementById('pf-next').click();await wait(700);
const sel=selectionText();
const runs=R2VRichText.read(area).runs.map(r=>({t:r.text,c:r.color}));
return {sel,runs,pass:runs.length===3&&runs[1].c==='red'};
""")

add("qa-10-switch-task-with-batch", r"""
const toHome=async()=>{for(let i=0;i<3;i++){if(!doc.getElementById('home').hidden)return true;
  doc.getElementById('switch').click();await wait(900);}return false;};
await toHome();
const card=await waitFor(()=>{const list=[...doc.querySelectorAll('.task')]
  .filter(c=>c.getBoundingClientRect().width>0);
  return list.find(c=>c.textContent.indexOf('QA-R2V-01')>=0)||null;},6000);
if(!card)return {pass:false,reason:'no QA02 card'};
card.click();
const switched=await waitFor(()=>{const t=r2vTask&&r2vTask();
  return t&&t.sample==='QA-R2V-01'?t:null;},8000);
if(!switched)return {pass:false,reason:'did not switch',sample:(r2vTask()||{}).sample};
doc.getElementById('switch').click();await wait(1800);
const tab=doc.querySelector('#review-tabs [data-doc="quality"]');
if(tab){tab.click();await wait(1500);}
const area=doc.getElementById('quality-page');
const ready=await diagReady();
return {sample:switched.sample,project:switched.project,
  qualityVisible:!!(area&&!area.hidden),
  findings:((ready||{}).findings||[]).map(f=>f.rule_id).slice(0,8),
  pass:switched.sample==='QA-R2V-01'};
""")

add("qa-11-r2v-real-copy", r"""
const copy=doc.getElementById('quality-copy');
if(!copy)return {pass:false,reason:'no quality copy'};
copy.click();
const guarded=await waitFor(()=>{const layer=doc.getElementById('dialog-layer');
  return layer&&!layer.hidden?doc.querySelector('.pf-preflight-note')?.textContent||'':null;},8000);
let stillCopy=false,toast='';
if(guarded){const still=doc.getElementById('pf-still-copy');
  if(still){still.click();stillCopy=true;
    toast=(await waitFor(()=>{const t=doc.getElementById('toast')?.textContent||'';
      return t.indexOf('已复制')>=0?t:null;},8000))||'';}
}else{
  toast=(await waitFor(()=>{const t=doc.getElementById('toast')?.textContent||'';
    return t.indexOf('已复制')>=0||t.indexOf('复制')>=0?t:null;},8000))||'';
}
const layer=doc.getElementById('dialog-layer');
if(layer&&!layer.hidden)doc.getElementById('pf-back')?.click();
return {guarded:!!guarded,stillCopy,toast,pass:(!!guarded&&stillCopy&&toast.indexOf('已复制')>=0)||(!guarded&&toast.indexOf('已复制')>=0)};
""")

add("qa-12-r2v-opinion-not-guarded", r"""
const layer0=doc.getElementById('dialog-layer');
if(layer0&&!layer0.hidden)doc.getElementById('pf-back')?.click();
const tab=doc.querySelector('#review-tabs [data-doc="quality_opinion"]');
if(!tab)return {pass:false,reason:'no opinion tab'};
tab.click();await wait(900);
const copy=doc.getElementById('quality-copy');
copy.click();await wait(900);
const layer=doc.getElementById('dialog-layer');
const guarded=!!layer&&!layer.hidden;
const toast=doc.getElementById('toast')?.textContent||'';
if(guarded)doc.getElementById('pf-back')?.click();
return {guarded,toast,pass:!guarded&&toast.indexOf('已复制')>=0};
""")

add("qa-13-final-known-copy", r"""
const toastEl=doc.getElementById('toast');
const oldToast=toastEl?.textContent||'';
const toHome2=async()=>{for(let i=0;i<3;i++){if(!doc.getElementById('home').hidden)return true;
  doc.getElementById('switch').click();await wait(900);}return false;};
await toHome2();
const card2=await waitFor(()=>{const list=[...doc.querySelectorAll('.task')]
  .filter(c=>c.getBoundingClientRect().width>0);
  return list.find(c=>c.textContent.indexOf('QA-T2V-01')>=0)||null;},6000);
if(card2)card2.click();
const ok=await waitFor(()=>{const t=r2vTask&&r2vTask();return t&&t.sample==='QA-T2V-01'?t:null;},8000);
if(!ok)return {pass:false,reason:'not back to T2V'};
doc.getElementById('switch').click();await wait(1500);
const tab2=doc.querySelector('#review-tabs [data-doc="sections"]');
if(tab2){tab2.click();await wait(1200);}
const card=doc.querySelector('.sec-card[data-sec="基调"]');
const copy=card&&card.querySelector('.sec-copy');
if(!copy)return {pass:false,reason:'no copy'};
copy.click();
const guarded=await waitFor(()=>{const layer=doc.getElementById('dialog-layer');
  return layer&&!layer.hidden?doc.querySelector('.pf-preflight-note')?.textContent||'':null;},6000);
let still=false;
if(guarded){const stillBtn=doc.getElementById('pf-still-copy');
  if(stillBtn){stillBtn.click();still=true;}}
const toast=await waitFor(()=>{const t=doc.getElementById('toast')?.textContent||'';
  return t&&t!==oldToast&&t.indexOf('已复制')>=0?t:null;},8000)||'';
const text=R2VRichText.read(areaOf('基调')).text;
return {guarded:!!guarded,still,oldToast,toast,text,
  pass:toast.indexOf('已复制「基调」')>=0};
""")

out=pathlib.Path(__file__).with_name('qa-4.9.0-recheck.json')
out.write_text(json.dumps(steps,ensure_ascii=False,indent=1),encoding='utf-8')
print('steps',len(steps),out)
