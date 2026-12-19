/* Always-visible task-list scrollbar, backed by the native scroll container. */
(()=>{
 const list=$('tasks'),shell=document.createElement('div');shell.className='task-scroll-shell';list.before(shell);shell.append(list);
 list.tabIndex=0;list.setAttribute('aria-label','任务序列，可拖动右侧滚动条或使用上下键翻动');
 list.addEventListener('keydown',e=>{if(e.target!==list)return;const maximum=Math.max(0,list.scrollHeight-list.clientHeight),positions={Home:0,End:maximum,PageUp:list.scrollTop-list.clientHeight*.85,PageDown:list.scrollTop+list.clientHeight*.85,ArrowUp:list.scrollTop-48,ArrowDown:list.scrollTop+48};if(e.key in positions){e.preventDefault();list.scrollTop=Math.max(0,Math.min(maximum,positions[e.key]))}});
})();
