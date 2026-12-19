// Use only harness_media.py with synthetic assets.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtempSync} from 'node:fs';
import {tmpdir} from 'node:os';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'chrome'});
const server=spawn(process.env.PYTHON||'python3',['harness_media.py'],{
 env:{...process.env,PC_TEST_SAVE:"1",R2V_CLIENT_DATA:mkdtempSync(tmpdir()+'/pc-regression-')},stdio:['ignore','pipe','inherit']
});
try{
 const [data]=await once(server.stdout,'data');
 const page=await browser.newPage();
 page.setDefaultTimeout(8000);
 const errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto(JSON.parse(data.toString()).url);
 await page.waitForFunction(()=>tasks.length===2);
 await page.reload();
 await page.waitForFunction(()=>tasks.length===2);
 await page.evaluate(()=>{setPage('review');document.querySelector('#review-tabs [data-doc=quality]').click();});
 const expectedRuns=[{text:'开头',color:'black'},{text:'保留',color:'red'},{text:'结尾',color:'blue'}];
 const mixed=await page.evaluate(async runs=>{
   const id=current,area=$('quality-page');
   R2VRichText.write(area,'开头保留结尾',runs);
   area.dispatchEvent(new Event('input',{bubbles:true}));
   await window.__r2vQualityFlush(id);
   await changeTask(tasks.find(t=>t.id!==id).id);
   if(current===id)throw Error('未切换任务');
   await changeTask(id);
   return [id,R2VRichText.flattenFrom(area.childNodes,area).runs];
 },expectedRuns);
 assert.deepEqual(mixed[1],expectedRuns);
 await page.reload();
 await page.waitForFunction(()=>tasks.length===2);
 const restored=await page.evaluate(async id=>{
   setPage('review');
   if(current!==id)await changeTask(id);
   document.querySelector('#review-tabs [data-doc=quality]').click();
   const original=api;
   let copied;
   try{
     api=async(a,d)=>{
       if(a==='copy_quality_document'){copied=d.document;return {message:'ok'};}
       if(a==='proofread_check'||a==='proofread_preflight')return {message:JSON.stringify({status:'ok',count:0,task_id:id,findings:[]})};
       return original(a,d);
     };
     await $('quality-copy').onclick();
     return [task().quality_document.runs,copied.runs,copied.text];
   }finally{api=original;}
 },mixed[0]);
 assert.deepEqual(restored,[expectedRuns,expectedRuns,'开头保留结尾']);
 assert.deepEqual(errors,[]);
} finally {server.kill();await browser.close();}
