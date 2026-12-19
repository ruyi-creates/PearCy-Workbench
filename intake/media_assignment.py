"""Correct local video assignments without deleting media or task content."""
from pathlib import Path
import copy,hashlib,uuid
from . import identity
from .model import ROLE_TARGET,ROLE_VIDEO
from .task_library import atomic_json,safe_folder,persist

def version(info,record):
    revision=(record or {}).get('assignment_revision','')
    return str(info.st_mtime_ns)+(':'+revision if revision else '')

def target_info(tool,task):
    asset=next((a for a in task['assets'] if a['role']==ROLE_TARGET),None)
    if not asset or not tool.state:return None
    record=tool.state.get_asset_record(task,asset) or {};path=tool._asset_full_path(task,asset)
    if not path or not Path(path).is_file():return None
    stat=Path(path).stat();aid='%s#%s'%(asset['role'],asset['index'])
    fid=hashlib.sha256((identity.task_key(task)+'|'+aid).encode()).hexdigest()[:32]
    descriptor={'fileId':fid,'version':version(stat,record),'size':stat.st_size}
    fingerprint=record.get('sha256') or str(Path(path).resolve())+'|'+str(stat.st_mtime_ns)+'|'+str(stat.st_size)
    return fingerprint,descriptor,':'.join(str(descriptor[k]) for k in ('fileId','version','size'))

def remember(tool,task):
    info=target_info(tool,task)
    if not info:
        asset=next((a for a in task['assets'] if a['role']==ROLE_TARGET),None)
        record=tool.state.get_asset_record(task,asset) if asset else None
        if record and record.get('sha256'):info=(record['sha256'],None,None)
        else:return
    tid=identity.task_key(task);tool._load_markers()
    task.setdefault('video_review_states',{})[info[0]]={'markers':copy.deepcopy(tool._review_markers.get(tid,[])),
        'view':copy.deepcopy(tool._load_view(tid)),'duration':copy.deepcopy(tool._load_durations().get(tid))}

def activate(tool,task):
    info=target_info(tool,task)
    saved=task.get('video_review_states',{}).get(info[0],{}) if info else {}
    task['video_review_pending']=copy.deepcopy(saved)
    task['video_review_pending'].setdefault('markers',[])
    tool.state.save()
    sync(tool,task)

def sync(tool,task):
    if 'video_review_pending' not in task:return
    from .task_transfer import _views
    tid=identity.task_key(task);saved=task['video_review_pending'];info=target_info(tool,task)
    tool._load_markers();tool._review_markers[tid]=copy.deepcopy(saved.get('markers',[]))
    atomic_json(Path(tool._marker_root),tool._review_markers)
    views=_views(tool);views[tid]={'position':saved.get('view',{}).get('position',0),'mediaKey':info[2] if info else ''}
    atomic_json(tool._view_path,views)
    durations=tool._load_durations();old=saved.get('duration')
    if info and old and isinstance(old.get('duration'),(int,float)):durations[tid]={**info[1],'duration':old['duration']}
    else:durations.pop(tid,None)
    atomic_json(Path(tool.current_batch_dir)/'_r2v_media_durations.json',durations)
    del task['video_review_pending'];tool.state.save()

def swap(tool,task,reference):
    if not tool.state:raise ValueError('请先补入视频')
    if tool._review_download_busy() or getattr(tool,'_transfer_busy',False):raise ValueError('请等待当前文件处理完成后互换')
    if task.get('task_status','active')!='active':raise ValueError('请先恢复此题')
    targets=[a for a in task['assets'] if a['role']==ROLE_TARGET]
    ref=next((a for a in task['assets'] if a['role']==ROLE_VIDEO and '%s#%s'%(a['role'],a['index'])==reference),None)
    if len(targets)!=1 or ref is None:raise ValueError('请选择一个参考视频与本题目标视频互换')
    target=targets[0];folder=safe_folder(tool,task);records=[]
    for asset in (ref,target):
        path=tool._asset_full_path(task,asset);record=tool.state.get_asset_record(task,asset)
        if not path or not record or not Path(path).is_file():raise ValueError('两份视频都需先下载或导入')
        if not Path(path).resolve().is_relative_to(folder):raise ValueError('视频路径不在本题文件夹内')
        records.append(record)
    tid=identity.task_key(task);before=copy.deepcopy(task);old=copy.deepcopy(tool.state.asset_records.get(tid,{}))
    try:
        remember(tool,task)
        for asset,incoming in zip((ref,target),reversed(records)):
            record=copy.deepcopy(incoming);record.update({'role':asset['role'],'index':asset['index'],'source_url':asset['url'],
                'original_filename':asset['original_filename'],'local_assignment_override':True,'assignment_revision':uuid.uuid4().hex,'skip_download':False,'library_skip':False})
            tool.state.asset_records[tid][tool.state.asset_uid(asset)]=record
        info=target_info(tool,task);task['video_review_pending']=copy.deepcopy(task.get('video_review_states',{}).get(info[0],{'markers':[]}))
        tool.state.save()
    except Exception:
        task.clear();task.update(before);tool.state.asset_records[tid]=old
        raise
    sync(tool,task);persist(tool)
    from .row_identity import _write_exports
    _write_exports(tool,task)
    tool._rebuild_list()
    return '参考与目标视频已互换；稿件保留，时间点随各自视频保存。再点一次可换回。'
