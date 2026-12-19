"""Import an explicitly selected file into one asset, without blocking Tk."""
from pathlib import Path
import hashlib,os,sys,tempfile,threading,time,uuid
from . import identity,validate
from .model import ST_FAILED,ST_DOWNLOADED
from .parser import _basename
from .state import BatchState
from .task_library import safe_folder

def ensure_batch(tool):
    if tool.state:return
    parent=Path(tool.out_entry.get().strip() or Path.home()/'Downloads'/'R2V素材')
    parent.mkdir(parents=True,exist_ok=True)
    folder=parent/('R2V任务_'+time.strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:6]);folder.mkdir()
    tool.current_batch_dir=str(folder);tool.state=BatchState(folder)
    for task in tool.tasks:tool.state.register_task(task)
    tool.state.save();tool._set_out_path(str(parent));tool.config['output_root']=str(parent.resolve())
    sys.modules[type(tool).__module__].save_config(tool.config)

def copy_checked(source,directory,role):
    source=Path(source).resolve(strict=True);directory=Path(directory)
    if not source.is_file():raise ValueError('请选择一个本地媒体文件')
    directory.mkdir(parents=True,exist_ok=True)
    handle,name=tempfile.mkstemp(prefix='.r2v-local-',suffix=source.suffix,dir=directory)
    temporary=Path(name);digest=hashlib.sha256();count=0
    try:
        with os.fdopen(handle,'wb') as output,source.open('rb') as input_file:
            while True:
                chunk=input_file.read(1024*1024)
                if not chunk:break
                output.write(chunk);digest.update(chunk);count+=len(chunk)
        kind,_=validate._sniff(str(temporary))
        expected={'reference_image':'image','reference_audio':'audio','reference_video':'video','target_video':'video'}[role]
        if kind!=expected:raise ValueError('所选文件类型不匹配：此项需要'+{'image':'图片','audio':'音频','video':'视频'}[expected])
        check=validate.validate_file(temporary)
        if check['status']==ST_FAILED:raise ValueError('文件校验失败：'+str(check['detail']))
        return {'temporary':str(temporary),'bytes':count,'sha256':digest.hexdigest(),'validation':check}
    except Exception:
        temporary.unlink(missing_ok=True);raise

def start(tool,task,asset,path,cid,replace=False):
    if getattr(tool,'_transfer_busy',False):raise ValueError('正在处理本地文件，请完成后重试')
    if tool._review_download_busy() and getattr(tool,'downloader',None):
        # 后台下载卡在不可达链接时，跳过该素材的下载并直接允许本地补入，不阻断工作台。
        tool.downloader.skip(identity.task_key(task),asset)
    if task.get('task_status','active')!='active':raise ValueError('请先恢复此题，再导入素材')
    source=Path(path).resolve(strict=True)
    if not source.is_file():raise ValueError('所选文件不存在')
    ensure_batch(tool)
    current=tool._asset_full_path(task,asset)
    record=tool.state.get_asset_record(task,asset) or {}
    if not replace and current and Path(current).is_file() and record.get('download_status') not in (None,'pending','failed','missing'):
        raise ValueError('此项已有可用文件，无须重复导入')
    task_folder=safe_folder(tool,task);directory=(task_folder/'附件').resolve()
    if not directory.is_relative_to(task_folder):raise ValueError('素材目录不在当前题目内')
    candidate=dict(asset)
    if not Path(candidate['original_filename']).suffix:
        query_name=_basename(candidate['url'])
        candidate['original_filename']=query_name if Path(query_name).suffix else candidate['original_filename']+source.suffix.lower()
    destination=(directory/tool.state.asset_safe_name(task,candidate)).resolve()
    if replace or record.get('local_assignment_override'):
        destination=destination.with_name(destination.stem+'_local_'+uuid.uuid4().hex[:8]+destination.suffix)
    if not destination.is_relative_to(directory):raise ValueError('素材文件路径不在当前题目内')
    tool._transfer_busy=True;tool._local_import_task=identity.task_key(task)
    tool._set_status('正在导入本地素材，可继续查看其他任务。');tool._publish_review(force=True)
    def work():
        result={'type':'review_local_media_done','cid':cid,'task':identity.task_key(task),'asset':asset,'filename':candidate['original_filename'],'local_filename':source.name,'replacement':replace,'destination':str(destination)}
        try:result.update(copy_checked(source,directory,asset['role']))
        except Exception as error:result['error']=str(error)
        tool.events.put(result)
    threading.Thread(target=work,daemon=True,name='r2v-local-import').start()

def finish(tool,event):
    tool._transfer_busy=False;tool._local_import_task=None;temporary=Path(event['temporary']) if event.get('temporary') else None
    try:
        if event.get('error'):raise ValueError(event['error'])
        task=next((t for t in tool.tasks if identity.task_key(t)==event['task']),None)
        if not task or task.get('task_status','active')!='active':raise ValueError('任务状态已变化，未导入文件')
        folder=safe_folder(tool,task);destination=Path(event['destination']).resolve()
        if not destination.is_relative_to(folder):raise ValueError('导入路径已变化')
        from .media_assignment import remember,activate
        asset=event['asset']
        if asset['role']=='target_video':remember(tool,task)
        if event.get('replacement'):
            previous=tool.state.get_asset_record(task,asset)
            if previous:task.setdefault('local_import_history',[]).append({'asset':tool.state.asset_uid(asset),'record':previous})
        os.replace(temporary,destination)
        asset=event['asset'];asset['original_filename']=event['filename'];check=event['validation']
        tool.state.update_asset_record(task,asset,{'download_status':ST_DOWNLOADED,'validation_status':check['status'],'relative_path':str(destination.relative_to(Path(tool.current_batch_dir).resolve())),'bytes':event['bytes'],'sha256':event['sha256'],'validation_detail':check['detail'],'validation_notes':check['notes'],'error':None,'skip_download':False,'library_skip':False,'imported_local':True})
        tool.state.update_asset_record(task,asset,{'local_filename':event.get('local_filename',event['filename']),'local_assignment_override':bool(event.get('replacement')),'assignment_revision':uuid.uuid4().hex})
        tool.state.register_task(task)
        if asset['role']=='target_video':activate(tool,task)
        tool.state.save();tool._rebuild_list();tool._publish_review(force=True)
        tool._review_server.finish(event['cid'],True,'本地素材已导入，可直接核对和复制。')
    except Exception as error:tool._review_server.finish(event['cid'],False,str(error))
    finally:
        if temporary:temporary.unlink(missing_ok=True)
