// Use only harness_media.py with synthetic assets.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtempSync} from 'node:fs';
import {tmpdir} from 'node:os';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'chrome'});
const server=spawn(process.env.PYTHON||'python3',['harness_media.py'],{
 env:{...process.env,R2V_CLIENT_DATA:mkdtempSync(tmpdir()+'/pc-regression-')},stdio:['ignore','pipe','inherit']
});
try{
 const [data]=await once(server.stdout,'data');
 const page=await browser.newPage();
 page.setDefaultTimeout(8000);
 const errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto(JSON.parse(data.toString()).url);
 await page.waitForFunction(()=>tasks.length===2);
 await page.locator('#switch').click();
 await page.waitForFunction(()=>target()?.readyState>=1);
 await page.locator('#review-tabs [data-doc=quality]').click();
 await page.evaluate(()=>{document.activeElement.blur();target().pause();target().currentTime=1.1;});
 const time=()=>page.evaluate(()=>target().currentTime);
 await page.keyboard.press('q');assert.ok(Math.abs(await time()-.1)<.05);
 await page.keyboard.press('e');assert.ok(Math.abs(await time()-1.1)<.05);
 await page.keyboard.down('w');assert.ok(await page.locator('.quality-original').isVisible());
 await page.keyboard.up('w');assert.ok(!await page.locator('.quality-original').isVisible());
 // The preceding keyboard seeks finish asynchronously. Start a separate drag
 // after the player and layout have settled, then sample two decoded positions.
 await page.waitForFunction(()=>!target().seeking&&target().readyState>=2&&!$('seek').disabled);
 await page.locator('#seek').scrollIntoViewIfNeeded();
 const rail=await page.locator('#seek').boundingBox();
 const x=f=>rail.x+7+(rail.width-14)*f;
 const y=rail.y+rail.height/2;
 await page.evaluate(()=>{
  window.dragCounts={pause:0,seeking:0};
  for(const name of Object.keys(dragCounts))target().addEventListener(name,()=>dragCounts[name]++);
 });
 await page.mouse.move(x(.8),y);await page.mouse.down();
 await page.mouse.move(x(.6),y,{steps:10});
 await page.waitForFunction(()=>dragCounts.seeking>=1&&!target().seeking);
 await page.mouse.move(x(.25),y,{steps:16});
 await page.waitForFunction(()=>dragCounts.seeking>=2);
 const counts=await page.evaluate(()=>dragCounts);
 console.log('reverse',counts);
 assert.ok(counts.pause<=1&&counts.seeking>=2);
 await page.mouse.up();
 await page.waitForFunction(()=>target().paused&&!target().seeking);
 assert.ok(await page.evaluate(()=>Math.abs(target().currentTime/target().duration-.25)<.02));
 const area=page.locator('#quality-page');
 await area.fill('q');
 await page.keyboard.type('we');
 assert.equal(await area.innerText(),'qwe');
 await area.evaluate(el=>getSelection().selectAllChildren(el));
 for(const [pair,expected] of [['【】','【qwe】'],['（）','（qwe）'],['（）','qwe'],['｜','qwe｜'],['-','qwe｜-']]){

  await area.evaluate(el=>{getSelection().selectAllChildren(el);el.dispatchEvent(new PointerEvent('pointerup',{bubbles:true}));});
  await page.locator('#quickPairs').waitFor({state:'visible'});
  assert.deepEqual(await page.locator('#quickPairs button').allTextContents(),['【】','（）','<>','{}','《》','｜','-']);
  assert.ok((await page.locator('#quickPairs').boundingBox()).height<=31);
  await page.locator('[data-paired="'+pair+'"]').click();
  assert.equal(await area.innerText(),expected);
 }
 await page.locator('#shortcutSettings').click();
 await page.locator('#cancelKeys').click();
 await area.fill('主体一 主体二');
 await page.keyboard.press('Control+f');
 await page.locator('#docFind input[type="search"]').fill('主体');
 assert.equal(await page.locator('#docFind output').innerText(),'1/2');
 await page.keyboard.press('Enter');
 assert.equal(await page.locator('#docFind output').innerText(),'2/2');
 await page.keyboard.press('Escape');
 assert.equal(await area.innerText(),'主体一 主体二');
 await area.fill('<图片1>');
 const point=await area.evaluate(el=>{
  task().assets.find(a=>a.role==='image').index=1;
  const range=document.createRange();range.selectNodeContents(el);
  const b=range.getBoundingClientRect();getSelection().collapseToEnd();return [b.x+10,b.y+6];
 });
 await page.mouse.move(...point);
 await page.locator('.pf-hover button[aria-label="保持预览"]').click();
 await page.mouse.move(1,1);
 await page.waitForTimeout(600);
 await page.locator('.pf-hover img').click();
 await page.locator('#r2v-media-viewer img').waitFor({state:'visible'});
 await page.keyboard.press('Escape');
 await page.keyboard.press('Escape');
 assert.ok(await page.evaluate(()=>{
  const card=document.createElement('div');card.id='demoCard';card.style.cssText='position:fixed;top:80px;left:20px;z-index:19000';document.body.append(card);card.textContent='主体说明';
  const i=task().assets.findIndex(a=>a.role==='video');
  task().assets[i].index=1;
  R2VProofread.addDefinitionMedia(card,'<视频1>');
  openAsset(i);
  return card.firstElementChild?.querySelector('video')&&card.lastChild.nodeType===3;
 }));
 await page.locator('#demoCard button').first().click();
 await page.waitForFunction(()=>!document.querySelector('#demoCard video').paused);
 await page.locator('#demoCard button').last().click();
 await page.locator('#r2v-media-viewer video').waitFor({state:'visible'});
 await page.keyboard.press('Escape');
 await page.evaluate(()=>document.getElementById('demoCard').remove());
 for(const width of [1280,1366,1440,1920]){
  await page.setViewportSize({width,height:Math.round(width*9/16)});
  await page.waitForTimeout(250);
  const boxes=await page.evaluate(()=>['viewers','target-stage','reference-stage','reference-controls'].map(id=>document.getElementById(id).getBoundingClientRect().toJSON()));
  const [host,a,b,c]=boxes;
  console.log(width,boxes.map(r=>[r.x,r.y,r.width,r.height]));
  assert.ok(a.width>0&&a.height>0&&Math.abs(a.top-b.top)<2&&Math.abs(a.bottom-b.bottom)<2);
  assert.ok(b.right<=host.right+1&&c.right<=host.right+1&&Math.abs(a.width-b.width)<3);
  assert.equal(await page.locator('.warm-scroll,.manuscript-rail').count(),0);
 }
 for(const width of [1280,960,1366]){
  await page.setViewportSize({width,height:760});
  const divider=page.locator('.apple-splitter');
  for(const end of [width-10,5]){
   const box=await divider.boundingBox();
   await page.mouse.move(box.x+box.width/2,box.y+80);
   await page.mouse.down();await page.mouse.move(end,box.y+80,{steps:8});await page.mouse.up();
   const widths=await page.evaluate(()=>['.review-media','.review-doc'].map(s=>document.querySelector(s).getBoundingClientRect().width));
   console.log('split',width,widths);
   assert.ok(widths[0]>=320&&widths[1]>=300);
  }
  await divider.dblclick();
 }
 const laneTest=await page.evaluate(async()=>{
  const set=(id,n)=>{const el=$(id);el.value=n;el.dispatchEvent(new Event('input',{bubbles:true}))};
  set('target-volume',65);set('reference-volume',30);
  $('mute').click();
  const isolated=target().muted&&!referencePlayer().muted;
  $('mute').click();await volumeWrites;
  const prefs=await (await fetch(location.pathname+'prefs')).json();
  return [isolated,target().volume,referencePlayer().volume,prefs.targetVolume,prefs.referenceVolume];
 });
 assert.deepEqual(laneTest,[true,.65,.3,65,30]);
 await page.evaluate(()=>document.activeElement.blur());
 await page.keyboard.press('ArrowUp');
 assert.equal(await page.evaluate(()=>target().volume),.7);
 await page.keyboard.press('ArrowDown');
 await page.locator('#quality-side-toggle').click();
 const opinion=page.locator('#quality-opinion');
 await opinion.fill('质检意见');
 await page.keyboard.type('qwem');
 await opinion.evaluate(el=>{el.setSelectionRange(2,2);renderDocs();renderDocs()});
 assert.ok(await opinion.evaluate(el=>document.activeElement===el&&el.selectionStart===2));
 await page.keyboard.press('ArrowUp');
 assert.deepEqual(await page.evaluate(()=>[target().volume,target().muted]),[.65,false]);
 await page.keyboard.press('End');
 await page.keyboard.insertText('最终意见');
 assert.equal(await opinion.inputValue(),'质检意见qwem最终意见');
 // Exercise delayed snapshots and an IME commit without a trailing input.
 const copied=await page.evaluate(async()=>{

 const area=$('quality-page'), owner=task(), out={};

 const requests=[];
 const previous=api;
 try{
 api=async(a,d)=>{if(a==='proofread_preflight')return {message:JSON.stringify({status:'ok',count:0})};if(a==='proofread_check')return {message:JSON.stringify({task_id:current,findings:[]})};if(['copy_quality_document','save_quality_document'].includes(a)){
 requests.push([a,d.document.text,d.document.opinion]);return {message:'mock'};}
 return previous(a,d);};
 const change=text=>{area.textContent=text;area.dispatchEvent(new Event('input',{bubbles:true}));};
 const copy=async()=>{await $('quality-copy').onclick();return requests.filter(([a])=>a==='copy_quality_document').at(-1)[1]};
 const doc=text=>({text,runs:[{text,color:'black'}]});
 area.focus();change('模拟修改甲');
 out.normal=await copy();
 await window.__r2vQualityFlush(current);
 owner.quality_document=doc('模拟修改甲');renderDocs();
 owner.quality_document=doc('迟到旧稿');renderDocs();
 out.duringFocus=[area.innerText,await copy()];
 area.blur();renderDocs();out.afterBlur=area.innerText;
 area.focus();change('模拟修改乙');area.firstChild.nodeValue='最终候选丙';
 area.dispatchEvent(new CompositionEvent('compositionend',{data:'丙',bubbles:true}));
 out.composition=[area.innerText,await copy()];
 await window.__r2vQualityFlush(current);
 out.opinion=requests.at(-1)[2];
 out.saved=requests.filter(([a])=>a==='save_quality_document').at(-1)[1];
 const originalMock=api;
 let release,first=true;
 const hold=new Promise(resolve=>release=resolve);
 api=async(action,data)=>{
  if(action==='save_quality_document'&&first){first=false;await hold;}
  return originalMock(action,data);
 };
 change('首笔保存');const inFlight=window.__r2vQualityFlush(current);
 change('保存期间继续输入');release();await inFlight;
 out.last=requests.filter(([a])=>a==='save_quality_document').at(-1)[1];
 out.dirty=window.__r2vQualityDirty().length;
  return out;
 }finally{api=previous;}
 });
 assert.equal(copied.opinion,'质检意见qwem最终意见');
 assert.equal(copied.last,'保存期间继续输入');
 assert.equal(copied.dirty,0);
 assert.equal(copied.normal,'模拟修改甲');
 assert.deepEqual(copied.duringFocus,['模拟修改甲','模拟修改甲']);
 assert.equal(copied.afterBlur,'模拟修改甲');
 assert.deepEqual(copied.composition,['最终候选丙','最终候选丙']);
 assert.equal(copied.saved,'最终候选丙');
 // v5.1.3: Verify top-left compare-tools Sync Playback + pure bidirectional 1:1 sync.
 const syncResult = await page.evaluate(async () => {
  const tgt = target(), ref = referencePlayer(), btn = $('ref-sync-toggle');
  if (!tgt || !ref || !btn) return {ok: false, reason: 'missing players or button'};
  const inCompareTools = Boolean(btn.closest('.compare-tools'));
  const notInRefControls = !btn.closest('#reference-controls');
  tgt.pause(); ref.pause();
  tgt.muted = false; ref.muted = false;
  tgt.currentTime = 0.6; ref.currentTime = 0.1;
  btn.click();
  const autoMutedRef = ref.muted && !tgt.muted;
  const snappedOnEnable = Math.abs(ref.currentTime - 0.6) < 0.05;
  window.r2vSetPlaybackRate(1.5);
  const rateMatched = tgt.playbackRate === 1.5 && ref.playbackRate === 1.5;
  window.r2vSetPlaybackRate(1);
  seek(0.9);
  const seekMatched = Math.abs(tgt.currentTime - 0.9) < 0.05 && Math.abs(ref.currentTime - 0.9) < 0.05;
  const refSeek = $('ref-seek');
  refSeek.value = '0.35';
  refSeek.dispatchEvent(new Event('input', {bubbles: true}));
  const reverseSeekMatched = Math.abs(ref.currentTime - 0.35) < 0.05 && Math.abs(tgt.currentTime - 0.35) < 0.05;
  await togglePlay();
  const bothPlaying = !tgt.paused && !ref.paused;
  await toggleRef();
  const bothPaused = tgt.paused && ref.paused;
  btn.click();
  return {
   ok: true, inCompareTools, notInRefControls, autoMutedRef, snappedOnEnable,
   rateMatched, seekMatched, reverseSeekMatched, bothPlaying, bothPaused,
   disabledCleanly: !window.R2VSyncCompare.isEnabled()
  };
 });
 assert.deepEqual(syncResult, {
  ok: true, inCompareTools: true, notInRefControls: true, autoMutedRef: true, snappedOnEnable: true,
  rateMatched: true, seekMatched: true, reverseSeekMatched: true, bothPlaying: true, bothPaused: true,
  disabledCleanly: true
 });
 assert.deepEqual(errors,[]);
} finally {server.kill();await browser.close();}
