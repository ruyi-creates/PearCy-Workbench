"""Local metadata mirror in existing batch formats; never scan media at startup."""
import hashlib,json,os,shutil,threading,time
from pathlib import Path
from client_paths import data_dir

LOCK=threading.Lock()
FILES=['_r2v_batch_state.json','_r2v_review_drafts.json','_r2v_review_section_runs.json','_r2v_review_sections.json','_r2v_review_markers.json','_r2v_review_views.json','_r2v_review_draft_runs.json','_r2v_quality_documents.json','_r2v_review_quality.json','_r2v_recovery.json']

def checkpoint(tool):
    if not getattr(tool,'state',None) or not getattr(tool,'current_batch_dir',None) or not hasattr(tool,'tree'):return
    root=Path(tool.current_batch_dir)
    if root==data_dir()/'resume-batch' or root.parent==data_dir()/'resume-batches':
        index=data_dir()/'resume-index.json'
        if index.exists():
            info=json.loads(index.read_text(encoding='utf-8'));selected=tool._selected_task()
            from .identity import task_key
            info['selected']=task_key(selected) if selected else None
            tmp=index.with_suffix('.tmp');tmp.write_text(json.dumps(info),encoding='utf-8');os.replace(tmp,index)
        return
    cache=data_dir()/'resume-batches'/hashlib.sha256(str(root.resolve()).casefold().encode()).hexdigest()[:20]
    with LOCK:
        cache.mkdir(parents=True,exist_ok=True)
        for p in root.glob('_r2v*.json'):
            if p.is_file():
                tmp=cache/(p.name+'.tmp');shutil.copy2(p,tmp);os.replace(tmp,cache/p.name)
        selected=tool._selected_task()
        from .identity import task_key
        info={'batch':str(root),'cache':str(cache),'selected':task_key(selected) if selected else None}
        tmp=data_dir()/'resume-index.tmp';tmp.write_text(json.dumps(info),encoding='utf-8');os.replace(tmp,data_dir()/'resume-index.json')

def restore(tool):
    from .state import BatchState
    index=data_dir()/'resume-index.json'
    try:info=json.loads(index.read_text(encoding='utf-8'))
    except (OSError,ValueError):
        tool._startup_notice='正在寻找上次批次；也可通过“打开已有批次”选择原任务目录。'
        def discover():
            try:
                root=Path(tool.config.get('output_root',''))
                candidates=list(root.rglob('_r2v_batch_state.json')) if root.is_dir() else []
                if candidates:
                    latest=max(candidates,key=lambda p:p.stat().st_mtime)
                    tool.events.put({'type':'resume_initial_ready','path':str(latest.parent)})
            except OSError:pass
        threading.Thread(target=discover,daemon=True).start()
        return
    cache=Path(info.get('cache',str(data_dir()/'resume-batch')))
    state=BatchState.load(cache)
    if not state:return
    original_raw=info.get('batch','')
    if original_raw:
        tool._resume_target_batch=str(original_raw)
        if hasattr(tool,'_set_out_path'):
            try:tool._set_out_path(str(Path(original_raw).parent))
            except Exception:pass
    tool.current_batch_dir=str(cache);tool.state=state;tool.tasks=state.restore_tasks()
    tool._startup_notice='已从本机恢复稿件，正在检查原素材目录。'
    tool._rebuild_list()
    key=info.get('selected')
    if key and tool.tree.exists(key):tool.tree.selection_set(key)
    # An inaccessible share can block this daemon without blocking Tk or the UI.
    def locate():
        original=Path(info['batch'])
        while True:
            if original.is_dir():
                tool.events.put({'type':'resume_media_ready','path':str(original)});return
            tool.events.put({'type':'resume_media_missing'})
            time.sleep(3)
    threading.Thread(target=locate,daemon=True).start()

def reconnect(tool,path):
    # Local cache may contain newer saved edits; copy metadata back only after
    # the original batch has been found. Media is never copied or removed.
    cache=Path(tool.current_batch_dir)
    if cache!=data_dir()/'resume-batch' and cache.parent!=data_dir()/'resume-batches':return
    root=Path(path)
    for p in cache.glob('_r2v*.json'):
        destination=root/p.name
        if destination.exists() and destination.stat().st_mtime_ns>p.stat().st_mtime_ns:continue
        if destination.exists():shutil.copy2(destination,root/(p.name+'.before-resume'))
        tmp=root/(p.name+'.resume-tmp');shutil.copy2(p,tmp);os.replace(tmp,destination)
    tool.current_batch_dir=str(root);tool.state.output_root=str(root)
    parent_dir=str(root.parent)
    if hasattr(tool,'_set_out_path'):
        try:tool._set_out_path(parent_dir)
        except Exception:pass
    if isinstance(getattr(tool,'config',None),dict):
        tool.config['output_root']=parent_dir
    from .state import BatchState
    tool.state=BatchState.load(root);tool.tasks=tool.state.restore_tasks()
    tool._startup_notice='已恢复上次批次及素材目录。';tool._rebuild_list()
