/* Count selected Unicode characters; whitespace excluded, punctuation included. */
(()=>{const selector='#quality-page,#quality-opinion,#review-doc,#home-doc,#sections-doc';
 const badge=document.createElement('span');badge.id='manuscript-selection-count';badge.setAttribute('role','status');badge.setAttribute('aria-live','polite');badge.hidden=true;
 const host=document.querySelector('.review-doc .phead')||document.body;host.append(badge);
 function update(){let text='';const active=document.activeElement;
  if(active?.matches('textarea,input')&&active.closest(selector)){text=active.value.slice(active.selectionStart||0,active.selectionEnd||0);}
  else{const selection=getSelection();const element=n=>n?.nodeType===1?n:n?.parentElement;if(selection?.rangeCount&&element(selection.anchorNode)?.closest(selector)&&element(selection.focusNode)?.closest(selector))text=selection.toString();}
  const count=Array.from(text.replace(/\s/gu,'')).length;badge.textContent='选中 '+count+' 字（不含空白）';badge.hidden=!count;badge.dataset.count=String(count);
 }
 let frame=0;const schedule=()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(update);};
 document.addEventListener('selectionchange',schedule);document.addEventListener('select',schedule,true);document.addEventListener('input',schedule,true);document.addEventListener('keyup',schedule,true);document.addEventListener('pointerup',schedule,true);
})();
