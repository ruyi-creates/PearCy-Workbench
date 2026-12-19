"""Editable source-row metadata with safe, deferred task-folder synchronization."""
from pathlib import Path
import copy,json,time
from . import identity,paths,export
from .task_library import atomic_json,safe_folder,persist
from .model import MANUAL_NAME_DEFAULT

_JOURNAL='_r2v_行号同步.json'


def _busy(tool):
    worker=getattr(tool,'worker',None)
    return tool._review_download_busy() or bool(worker and worker.is_alive()) or bool(getattr(tool,'_transfer_busy',False))


def _destination(tool,task):
    old=safe_folder(tool,task);root=Path(tool.current_batch_dir).resolve()
    if Path(tool.state.output_root).resolve()!=root:raise ValueError('当前批次目录与任务记录不一致')
    name=paths.safe_dirname(identity.folder_name(task),max_chars=160)
    new=(root/name).resolve()
    if new==root or not new.is_relative_to(root) or new.parent!=root:raise ValueError('新的题目目录不在当前批次内')
    for other in tool.tasks:
        if other is not task and safe_folder(tool,other) in (old,new):raise ValueError('此文件夹被另一道题使用，未移动文件')
    return root,old,new


def relocated_asset_path(state,task,relative):
    """Read-only recovery lookup for verification before the UI is restored."""
    if not task or not task.get('row_folder_pending'):return None
    try:
        root=Path(state.output_root).resolve();old=(root/task['folder']).resolve()
        new=(root/paths.safe_dirname(identity.folder_name(task),max_chars=160)).resolve()
        path=(root/relative).resolve()
        if old==root or new==root or not old.is_relative_to(root) or not new.is_relative_to(root) or not path.is_relative_to(old) or old.exists():return None
        journal=json.loads((new/_JOURNAL).read_text(encoding='utf-8'))
        if journal!={'task_key':identity.task_key(task),'from':task['folder'],'to':new.name}:return None
        candidate=(new/path.relative_to(old)).resolve()
        return candidate if candidate.is_relative_to(new) else None
    except (OSError,ValueError,KeyError,TypeError):return None


def _write_exports(tool,task):
    folder=safe_folder(tool,task)
    if folder.is_dir():
        export.write_send_text(task,tool.state,str(folder),manual_name=tool.config.get('manual_name',MANUAL_NAME_DEFAULT))
        export.write_task_manifest(task,tool.state,str(folder),manual_name=tool.config.get('manual_name',MANUAL_NAME_DEFAULT))
    export.write_batch_manifest(tool.state,tool.tasks,tool.current_batch_dir)
    export.write_result_report(tool.state,tool.tasks,tool.current_batch_dir,manual_name=tool.config.get('manual_name',MANUAL_NAME_DEFAULT))


def _sync_one(tool,task):
    root,old,new=_destination(tool,task);key=identity.task_key(task)
    if not task.get('row_folder_pending'):new=old
    original_folder=task['folder'];records=tool.state.asset_records.get(key,{})
    original_records=copy.deepcopy(records);moved=False
    # Check every asset path before moving anything. Shared paths inside the
    # batch stay unchanged; only paths under this exact folder are rewritten.
    replacements={}
    for aid,record in records.items():
        relative=record.get('relative_path')
        if not relative:continue
        path=(root/relative).resolve()
        if path==root or not path.is_relative_to(root):raise ValueError('素材路径越出当前批次，未移动文件')
        if path.is_relative_to(old):replacements[aid]=str((new/path.relative_to(old)).relative_to(root))
    if old!=new:
        if old.exists():
            if not old.is_dir():raise ValueError('原题目目录不是文件夹')
            if new.exists():raise ValueError('新行号对应的文件夹已存在，未覆盖；行号已保存')
            marker=old/_JOURNAL
            if marker.exists() and json.loads(marker.read_text(encoding='utf-8')).get('task_key')!=key:raise ValueError('目录的题目身份不一致，未移动文件')
            atomic_json(marker,{'task_key':key,'from':original_folder,'to':new.name})
            # Both resolved absolute paths were checked against the batch above.
            old.rename(new);moved=True
        elif new.exists():
            marker=new/_JOURNAL
            if not marker.is_file():raise ValueError('目标目录已存在且不能确认属于本题，未覆盖')
            journal=json.loads(marker.read_text(encoding='utf-8'))
            if journal!={'task_key':key,'from':original_folder,'to':new.name}:raise ValueError('目录的行号同步记录不匹配，未覆盖')
        # With no local files yet, only the future download destination changes.
    try:
        with tool.state._lock:
            task['folder']=str(new.relative_to(root))
            for aid,relative in replacements.items():records[aid]['relative_path']=relative
            task['row_folder_pending']=False;task['row_sync_note']='行号、文件夹和清单已同步。'
            tool.state.save()
    except Exception:
        # The durable intent still points to the original folder. A journal in
        # the moved directory permits recovery if a platform lock blocks rollback.
        task['folder']=original_folder;task['row_folder_pending']=True
        tool.state.asset_records[key]=original_records
        if moved:
            try:new.rename(old)
            except OSError:pass
        raise
    try:
        _write_exports(tool,task);task['row_exports_pending']=False
        persist(tool)
    except Exception as exc:
        task['row_exports_pending']=True;task['row_sync_note']='行号已保存；清单待同步：'+str(exc)
        tool.state.save()


def sync_pending(tool,force=False):
    if not tool.state or not tool.current_batch_dir or _busy(tool):return
    now=time.monotonic()
    if not force and now<getattr(tool,'_row_sync_after',0):return
    tool._row_sync_after=now+5
    for task in tool.tasks:
        if not task.get('row_folder_pending') and not task.get('row_exports_pending'):continue
        try:_sync_one(tool,task)
        except Exception as exc:
            task['row_sync_note']='行号已保存；文件夹待同步：'+str(exc)
            try:tool.state.save()
            except OSError:pass


def set_identity(tool,task,row,display):
    if not isinstance(row,str) or not isinstance(display,str):raise ValueError('行号与备注格式不正确')
    row=row.strip();display=display.strip()
    if row and (not row.isascii() or not row.isdecimal() or not 0<int(row)<=10000000):raise ValueError('原表行号请填正整数，文字放在备注中')
    if len(display)>100:raise ValueError('备注请控制在100字内')
    value=int(row) if row else None
    if not display and value is None:display=task['sample_id']
    changed=value!=task.get('original_row')
    before=copy.deepcopy(task)
    task['original_row']=value;task['display_id']=display
    if tool.state:
        tool.state.register_task(task)
        if changed:task['row_folder_pending']=True
        if changed or task.get('row_folder_pending'):
            task['row_sync_note']='行号已保存，当前文件处理结束后同步文件夹。' if _busy(tool) else '正在同步文件夹。'
        task['row_exports_pending']=True
    try:
        if tool.state:tool.state.save()
        else:persist(tool)
    except Exception:
        task.clear();task.update(before)
        raise
    sync_pending(tool,force=True)
    tool._rebuild_list()
    return task.get('row_sync_note') or '行号和备注已保存，两处列表已同步。'
