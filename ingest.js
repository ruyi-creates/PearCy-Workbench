/* Paste -> identify -> download. A row number is optional, never invented. */
(()=>{
 const paste=$('paste'),rows=$('rows'),grab=$('grab');let timer=null;
 const progress=document.createElement('div');progress.className='paste-progress';progress.setAttribute('role','status');$('input-error').before(progress);
 const locate=document.createElement('button');locate.type='button';locate.className='paste-locate';locate.hidden=true;progress.after(locate);
 let latestTask=null;
 locate.onclick=async()=>{if(!latestTask)return;await reload();if(tasks.some(t=>t.id===latestTask)){await changeTask(latestTask);for(const list of [$('tasks'),document.querySelector('.review-task-rail')]){[...list.querySelectorAll('[data-task-key]')].find(n=>n.dataset.taskKey===latestTask)?.scrollIntoView({block:'nearest'})}}};
 paste.placeholder='粘贴原表整行任务，自动识别并抓取素材…';
 rows.placeholder='行号可选';rows.title='留空使用样本ID作为显示编号，不推测原表行号';
 const label=rows.closest('.counter')?.querySelector('span');if(label)label.textContent='行号可选 · 留空用样本ID';
 grab.textContent='立即抓取';
 async function submit(){
  clearTimeout(timer);timer=null;if(ingesting)return;
  const submitted=paste.value,labels=rows.value;
  if(!submitted.trim()){
   if(tasks.length){try{queueRequested=false;await api('start');await reload()}catch(e){$('input-error').textContent=e.message}}else $('input-error').textContent='先粘贴原表任务，粘贴后会自动抓取';
   return;
  }
  ingesting=true;grab.disabled=true;grab.textContent='识别中…';$('input-error').textContent='';progress.textContent='正在识别任务…';locate.hidden=true;let committed=false,summary='';
  try{
   const result=await api('ingest',{text:submitted,rows:labels,mode:$('rescan-mode')?.checked?'rescan':'normal'});
   committed=true;summary=result.message||'任务已保存。';
   if(paste.value===submitted&&rows.value===labels){paste.value='';rows.value=''}
   progress.textContent=summary+' 正在读取列表…';
   const response=await clientFetch(BASE+'state');if(!response.ok)throw Error('读取任务状态失败');const latest=await response.json();
   await reload();
   const outcome=latest.ingest_result;latestTask=outcome?.task_ids?.at(-1)||null;
   if(latestTask){locate.textContent=outcome.added||outcome.restored?'查看刚加入的题目':'查看已存在的题目';locate.hidden=false}
   if(latestTask&&(outcome.added||outcome.restored)){[...$('tasks').querySelectorAll('[data-task-key]')].find(node=>node.dataset.taskKey===latestTask)?.scrollIntoView({block:'nearest',inline:'nearest'})}
   if(latest.busy||latest.parsing){queueRequested=true;progress.textContent=summary+' 当前队列完成后继续抓取'}
   else{queueRequested=false;await api('start');progress.textContent=summary+' 已开始抓取，可继续粘贴下一题'}
   if(snapshot.download_dir)progress.textContent+=' · 下载目录：'+snapshot.download_dir;
  }catch(error){$('input-error').textContent=error.message||'未识别成功，输入内容已保留';progress.textContent=committed?summary+' 抓取未启动，可从列表重试。':'未加入列表，输入内容已保留，请查看上方原因';}
  finally{
   ingesting=false;grab.disabled=false;grab.textContent='立即抓取';
   if(paste.value.trim()&&paste.value!==submitted)schedule();
  }
 }
 function schedule(){clearTimeout(timer);if(paste.value.trim())timer=setTimeout(submit,650)}
 function structuredClipboard(event){
  const html=event?.clipboardData?.getData('text/html');if(!html)return null;
  const doc=new DOMParser().parseFromString(html,'text/html'),candidates=[];
  const idRe=/^[A-Za-z0-9][A-Za-z0-9._-]{2,}$/,countRe=/^\d+\s*\/\s*\d+\s*\/\s*\d+$/;
  for(const table of doc.querySelectorAll('table')){
   const source=[...table.querySelectorAll('tr')].filter(row=>row.closest('table')===table).map(row=>[...row.children].filter(cell=>cell.matches('td,th')));
   const value=(cells,i)=>cells[i]?.textContent.trim()||'';
   const hasLink=(cells,i)=>/^https?:\/\//i.test(value(cells,i))||!!cells[i]?.querySelector('a[href]');
   const modes=new Set();
   for(const cells of source){
    if(value(cells,0)==='raw_id'&&value(cells,1)==='sample_id'&&value(cells,3)==='视频地址'||
       idRe.test(value(cells,1))&&/^(?:是|否|有|无|yes|no|true|false|[01])?$/i.test(value(cells,2))&&(hasLink(cells,3)||hasLink(cells,4)))modes.add('t2av');
    else if(value(cells,5)==='clip_url'&&value(cells,6)==='caption_v2'||
       idRe.test(value(cells,0))&&hasLink(cells,5)&&/##\s*基调/.test(value(cells,6)))modes.add('tv2');
    else if(idRe.test(value(cells,0))&&[3,4].some(i=>countRe.test(value(cells,i))))modes.add('r2v');
   }
   if(modes.size>1)return null;
   const [mode]=modes;
   if(!mode)continue;
   const data=source.filter(cells=>cells.some(cell=>cell.textContent.trim()||cell.querySelector('a[href]')));
   // 合并单元格无法安全还原成等宽列：交回浏览器默认粘贴（数据不丢），
   // 但必须明确提示，不能静默放弃结构化处理（规格 §3.3-7）。
   if(data.some(cells=>cells.some(cell=>cell.colSpan>1||cell.rowSpan>1))){
    window.note?.('检测到合并单元格，无法安全还原成等宽列。已按浏览器默认方式粘贴，如字段对不齐请回飞书逐格复制。');
    return null;
   }
   const rows=data.map(cells=>{
    const count=cells.findIndex((cell,i)=>[3,4].includes(i)&&countRe.test(cell.textContent.trim()));
    return cells.map((cell,i)=>{
     const copy=cell.cloneNode(true);copy.querySelectorAll('script,style').forEach(node=>node.remove());
     const linkCell=mode==='t2av'?[3,4].includes(i):mode==='tv2'?i===5:count>=0&&i>count&&i<=count+4;
     if(linkCell){for(const link of copy.querySelectorAll('a[href]')){const href=link.getAttribute('href');if(/^https?:\/\//i.test(href))link.replaceWith(doc.createTextNode(href+'\n'))}}
     copy.querySelectorAll('br').forEach(node=>node.replaceWith(doc.createTextNode('\n')));
     copy.querySelectorAll('p,div,li').forEach(node=>node.append(doc.createTextNode('\n')));
     const value=copy.textContent.replace(/\r\n?/g,'\n').trim();return /[\t\n"]/.test(value)?'"'+value.replace(/"/g,'""')+'"':value;
    }).join('\t');
   });candidates.push(rows.join('\n'));
  }
  return candidates.length===1?candidates[0]:null;
 }
 paste.addEventListener('paste',event=>{const table=structuredClipboard(event);if(table){event.preventDefault();paste.setRangeText(table,paste.selectionStart,paste.selectionEnd,'end');paste.dispatchEvent(new Event('input',{bubbles:true}))}clearTimeout(timer);timer=setTimeout(()=>{if(paste.value.trim())submit()},650)});
 paste.addEventListener('input',schedule);
 rows.addEventListener('input',()=>{if(paste.value.trim())schedule()});
 paste.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();submit()}});
 grab.onclick=submit;
 const recovery=document.createElement('p');recovery.className='paste-recovery-note';recovery.hidden=true;$('assets').before(recovery);
 const previousHome=renderHome;renderHome=function(...args){previousHome(...args);recovery.textContent=task().intake_note||'';recovery.hidden=!recovery.textContent};
})();
