"""Persistent task lifecycle and order shared by both workbench lists."""
from pathlib import Path
from datetime import datetime
import json,os,shutil,sys
from client_paths import data_dir
from . import identity

ACTIVE='active'
def status(task):return task.get('task_status',ACTIVE)

def safe_folder(tool,task):
    if not tool.state or not tool.current_batch_dir:raise ValueError('此题尚未建立素材目录')
    root=Path(tool.current_batch_dir).resolve()
    relative=Path(tool.state.task_dirname(task))
    if relative.is_absolute() or '..' in relative.parts:raise ValueError('任务目录不在当前批次内')
    path=(root/relative).resolve()
    if path==root or not path.is_relative_to(root):raise ValueError('任务目录不在当前批次内')
    return path

def atomic_json(path,value):
    temporary=Path(str(path)+'.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(temporary,path)

def restore_pending(tool):
    if tool.tasks or tool.state:return
    path=data_dir()/'pending-tasks.json'
    try:
        tasks=json.loads(path.read_text(encoding='utf-8'))
        if isinstance(tasks,list):
            tool.tasks=[t for t in tasks if isinstance(t,dict) and isinstance(t.get('assets'),list)]
            if tool.tasks:tool._rebuild_list()
    except (OSError,ValueError):pass

def persist(tool):
    if tool.state:
        for task in tool.tasks:tool.state.register_task(task)
        tool.state.save()
        atomic_json(data_dir()/'pending-tasks.json',[])
        root=Path(tool.current_batch_dir)
        lines=['# 任务归档索引','', '归档保留原题目文件夹；可在客户端“管理任务”中恢复。','']
        for task in tool.tasks:
            if status(task)!='archived':continue
            folder=safe_folder(tool,task)
            folder.mkdir(parents=True,exist_ok=True)
            key=identity.task_key(task)
            draft=getattr(tool,'_review_drafts',{}).get(key,'')
            record = {'task': task, 'draft': draft, 'folder': str(folder)}
            if task.get('project') == 't2v':
                tool._load_review_sections()
                tool._load_review_section_runs()
                record['sections'] = tool._review_sections.get(key)
                record['section_runs'] = tool._review_section_runs.get(key)
                record['alternate_sections'] = tool._review_sections.get(key+':alternate')
                record['alternate_runs'] = tool._review_section_runs.get(key+':alternate')
            atomic_json(folder/'_归档任务记录.json', record)
            label=str(task.get('display_id') or task.get('original_row') or task['sample_id'])
            lines.append('- '+label+' · '+task['sample_id']+' → '+str(folder.relative_to(root.resolve())))
        (root/'任务归档索引.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    else:atomic_json(data_dir()/'pending-tasks.json',tool.tasks)

def perform(tool,action,task,data):
    if action in ('task_archive','task_trash','task_purge') and task and identity.task_key(task)==getattr(tool,'_local_import_task',None):raise ValueError('此题正在导入本地文件，请完成后再操作')
    if action=='task_reorder':
        order=data.get('order')
        active={identity.task_key(t):t for t in tool.tasks if status(t)==ACTIVE}
        if not isinstance(order,list) or len(order)!=len(active) or any(not isinstance(k,str) for k in order) or set(order)!=set(active):raise ValueError('任务列表已变化，请刷新后重排')
        for index,key in enumerate(order):active[key]['list_order']=index
        tool.tasks=[active[k] for k in order]+[t for t in tool.tasks if status(t)!=ACTIVE]
        message='两处任务列表已同步排序，原题号保持不变。'
    elif action=='library_folder':
        folder=safe_folder(tool,task);folder.mkdir(parents=True,exist_ok=True)
        sys.modules[type(tool).__module__].open_path(str(folder))
        return '已打开题目文件夹。'
    elif action in ('task_archive','task_trash'):
        if task is None:raise ValueError('任务已不存在')
        task['task_status']='archived' if action=='task_archive' else 'trashed'
        task['library_updated']=datetime.now().isoformat(timespec='seconds')
        # Active transfers observe the persisted task status in their supervisor;
        # restoring immediately must not leave a permanent per-asset skip flag.
        message='已归档，文件保留在原题目文件夹。' if action=='task_archive' else '已移入回收站，两处列表均已移除。'
    elif action=='task_restore':
        if task is None:raise ValueError('任务已不存在')
        task['task_status']=ACTIVE
        task['list_order']=1+max((t.get('list_order',i) for i,t in enumerate(tool.tasks) if status(t)==ACTIVE),default=-1)
        tool.tasks=[t for t in tool.tasks if t is not task]+[task]
        if tool.state:
            for asset in task['assets']:
                if (tool.state.get_asset_record(task,asset) or {}).get('library_skip'):
                    tool.state.update_asset_record(task,asset,{'library_skip':False,'skip_download':False,'error':'已恢复，可重试下载'})
        message='已恢复到任务列表。'
    elif action=='task_purge':
        if task is None or status(task)!='trashed':raise ValueError('请先将任务移入回收站')
        if data.get('confirm') is not True:raise ValueError('请确认永久删除此题及本地素材')
        if tool._review_download_busy() or getattr(tool,'_parse_running',False) or getattr(tool,'_transfer_busy',False):raise ValueError('请先停止下载并等待本地文件处理完成，再永久删除文件')
        if tool.state:
            folder=safe_folder(tool,task)
            key=identity.task_key(task);metadata=[]
            metadata_files = [('_r2v_quality_documents.json','_quality_documents'),('_r2v_review_drafts.json','_review_drafts'),('_r2v_review_markers.json','_review_markers'),('_r2v_review_views.json','_views'),('_r2v_media_durations.json','_durations'),('_r2v_review_sections.json','_review_sections'),('_r2v_review_section_runs.json','_review_section_runs')]
            for filename,attribute in metadata_files:
                path=Path(tool.current_batch_dir)/filename
                if path.is_file():
                    values=json.loads(path.read_text(encoding='utf-8'))
                    if not isinstance(values,dict):raise ValueError('批次记录格式异常，未删除文件：'+filename)
                    values.pop(key,None)
                    if attribute in ('_review_sections','_review_section_runs'):values.pop(key+':alternate',None)
                    metadata.append((path,values))
            # Resolve and check the absolute boundary immediately before removal.
            if folder.exists():shutil.rmtree(folder)
            tool.state.tasks.pop(key,None);tool.state.asset_records.pop(key,None)
            for path,values in metadata:atomic_json(path,values)
            for filename,attribute in metadata_files:
                cached=getattr(tool,attribute,None)
                if isinstance(cached,dict):
                    cached.pop(key,None)
                    if attribute in ('_review_sections','_review_section_runs'):cached.pop(key+':alternate',None)
        tool.tasks=[t for t in tool.tasks if t is not task]
        message='已永久删除此题及其本地素材。'
    else:raise ValueError('未知任务操作')
    persist(tool)
    tool._rebuild_list()
    active=[t for t in tool.tasks if status(t)==ACTIVE]
    selected=tool._selected_task()
    if selected is None or status(selected)!=ACTIVE:
        if active:
            key=identity.task_key(active[0]);tool.tree.selection_set(key);tool._on_tree_select()
        else:tool.tree.selection_remove(*tool.tree.selection())
    return message
