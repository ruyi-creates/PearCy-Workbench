/* Select a local login file in the native dialog; no credential enters JS. */
(()=>{
 const button=document.createElement('button');button.textContent='连接飞书…';button.className='feishu-connect';
 button.onclick=async()=>{if(button.disabled)return;$('more').open=false;button.disabled=true;try{
  const result=await window.pywebview.api.connect_feishu();note(result.message);
  if(result.configured&&tasks.length){queueRequested=true;await reload()}
 }catch(e){note(e.message||'连接未完成，请检查本机登录态文件')}finally{button.disabled=false}};
 $('more').querySelector('.menulist').prepend(button);
})();
