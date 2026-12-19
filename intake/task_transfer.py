"""Portable single-task archive and batch-owned playback position."""
import copy,hashlib,json,math,os,shutil,stat,tempfile,threading,time,zipfile
from pathlib import Path
from . import identity
from .state import BatchState,STATE_FILENAME

def _views(self):
    path=Path(self.current_batch_dir)/'_r2v_review_views.json' if self.current_batch_dir else None
    if not hasattr(self,'_views') or getattr(self,'_view_path',None)!=path:
        self._view_path=path;self._views={}
        if path and path.is_file():
            try:self._views=json.loads(path.read_text(encoding='utf-8'))
            except (ValueError,OSError):pass
        if not isinstance(self._views,dict):self._views={}
    return self._views

def load_view(self,tid):return _views(self).get(tid,{})
def save_view(self,tid,value):
    if not self.current_batch_dir:raise ValueError('先抓取任务，再保存播放位置')
    if not isinstance(value,dict):raise ValueError('播放位置格式错误')
    t=value.get('position');key=value.get('mediaKey')
    if isinstance(t,bool) or not isinstance(t,(int,float)) or not math.isfinite(t) or not 0<=t<=86400 or not isinstance(key,str) or len(key)>200:raise ValueError('播放位置无效')
    data=_views(self);data[tid]={'position':round(t,3),'mediaKey':key}
    tmp=str(self._view_path)+'.tmp';Path(tmp).write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');os.replace(tmp,self._view_path)

def make_bundle(batch,task,markers,draft,view,destination,sections=None,section_runs=None,alternate=None,alternate_runs=None):
    tid=identity.task_key(task);base=Path(batch.output_root).resolve();state=copy.deepcopy(batch.to_dict());state['tasks']={tid:copy.deepcopy(task)};records=copy.deepcopy(batch.asset_records.get(tid,{}));state['asset_records']={tid:records};members=[]
    for rec in records.values():
        rel=rec.get('relative_path')
        if not rel:continue
        source=(base/rel).resolve()
        if not source.is_relative_to(base) or not source.is_file():raise ValueError('存在缺失素材，请先补下后导出')
        rel=rel.replace('\\','/');rec['relative_path']=rel
        members.append((rel,source))
    if len(members)!=len(task['assets']):raise ValueError('本题素材未收齐，先抓取后导出')
    payload={STATE_FILENAME:state,'_r2v_review_markers.json':{tid:markers},'_r2v_review_drafts.json':{tid:draft},'_r2v_review_views.json':{tid:view}}
    if task.get('project') == 't2v' and (sections is not None or alternate is not None):
        from .rich_text import plain_runs
        drafts = [(tid, sections, section_runs), (tid+':alternate', alternate, alternate_runs)]
        payload['_r2v_review_sections.json'] = {key: text for key, text, _ in drafts if text is not None}
        payload['_r2v_review_section_runs.json'] = {key: runs or plain_runs(text)
                                                   for key, text, runs in drafts if text is not None}
    from . import r2v_quality
    document=r2v_quality.load(str(base)).get(tid)
    if document is not None:payload[r2v_quality.FILENAME]={tid:document}
    tmp=str(destination)+'.partial'
    try:
        with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=1) as z:
            manifest=[]
            for name,value in payload.items():z.writestr(name,json.dumps(value,ensure_ascii=False,indent=1))
            for rel,source in members:
                digest=hashlib.sha256()
                info=zipfile.ZipInfo.from_file(source,rel);info.compress_type=zipfile.ZIP_DEFLATED
                with source.open('rb') as inp,z.open(info,'w') as out:
                    for chunk in iter(lambda:inp.read(1024*1024),b''):digest.update(chunk);out.write(chunk)
                manifest.append({'path':rel,'sha256':digest.hexdigest(),'mtime_ns':source.stat().st_mtime_ns})
            z.writestr('_r2v_portable_manifest.json',json.dumps({'version':1,'files':manifest}))
        os.replace(tmp,destination)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return str(destination)

def unpack_bundle(archive,parent):
    parent=Path(parent);parent.mkdir(parents=True,exist_ok=True);dest=Path(tempfile.mkdtemp(prefix='R2V导入_',dir=parent))
    try:
        with zipfile.ZipFile(archive) as z:
            infos=z.infolist();names=[i.filename for i in infos]
            if len(infos)>10000 or sum(i.file_size for i in infos)>20*1024**3 or len(names)!=len(set(names)):raise ValueError('任务包过大或有重复文件')
            for i in infos:
                p=(dest/i.filename).resolve()
                if '\\' in i.filename or ':' in i.filename or not p.is_relative_to(dest.resolve()) or stat.S_ISLNK(i.external_attr>>16):raise ValueError('任务包含不安全路径')
            if STATE_FILENAME not in names or '_r2v_portable_manifest.json' not in names:raise ValueError('不是有效的工作台任务包')
            z.extractall(dest)
        manifest=json.loads((dest/'_r2v_portable_manifest.json').read_text())
        for rec in manifest['files']:
            p=(dest/rec['path']).resolve()
            if not p.is_relative_to(dest.resolve()) or not p.is_file():raise ValueError('素材路径无效')
            h=hashlib.sha256()
            with p.open('rb') as f:
                for c in iter(lambda:f.read(1024*1024),b''):h.update(c)
            if h.hexdigest()!=rec['sha256']:raise ValueError('素材完整性校验失败')
            if isinstance(rec.get('mtime_ns'),int):os.utime(p,ns=(rec['mtime_ns'],rec['mtime_ns']))
        state=BatchState.load(dest)
        if state is None or len(state.tasks)!=1:raise ValueError('任务记录无法读取')
        for task in state.tasks.values():
            for rec in state.asset_records.get(identity.task_key(task),{}).values():
                rel=rec.get('relative_path')
                if rel and not (dest/rel).resolve().is_relative_to(dest.resolve()):raise ValueError('记录路径越界')
        return str(dest)
    except Exception:shutil.rmtree(dest,ignore_errors=True);raise

def transfer_task(self,action,task,cid):
    if self._review_download_busy() or self._parse_running or self._parse_queue:raise ValueError('请等当前抓取或识别完成后再导入/导出')
    if getattr(self,'_transfer_busy',False):raise ValueError('上一次任务包操作尚未完成')
    if action=='export_task':
        if not self.state:raise ValueError('请先抓取素材')
        tid=identity.task_key(task);self._load_markers();self._load_review_drafts();snapshot=copy.deepcopy(self.state)
        target=Path(self.current_batch_dir).parent/('R2V任务包_'+task['sample_id']+'_'+time.strftime('%Y%m%d_%H%M%S')+'.zip')
        markers=copy.deepcopy(self._review_markers.get(tid,[]));draft=self._review_drafts.get(tid,'');view=copy.deepcopy(load_view(self,tid));task=copy.deepcopy(task)
        sections = None
        section_runs = alternate = alternate_runs = None
        if task.get('project') == 't2v':
            self._load_review_sections()
            self._load_review_section_runs()
            sections = copy.deepcopy(self._review_sections.get(tid))
            section_runs = copy.deepcopy(self._review_section_runs.get(tid))
            alternate = copy.deepcopy(self._review_sections.get(tid+':alternate'))
            alternate_runs = copy.deepcopy(self._review_section_runs.get(tid+':alternate'))
        job=lambda:make_bundle(snapshot,task,markers,draft,view,target,sections,section_runs,alternate,alternate_runs)
    else:
        from tkinter import filedialog
        self.root.deiconify();self.root.lift()
        try:archive=filedialog.askopenfilename(parent=self.root,title='导入工作台任务包',filetypes=[('任务ZIP','*.zip')])
        finally:self.root.iconify()
        if not archive:self._review_server.finish(cid,True,'已取消导入');return
        parent=self.out_entry.get().strip()
        if not parent:raise ValueError('请先选择下载目录')
        job=lambda:unpack_bundle(archive,parent)
    self._transfer_busy=True
    def work():
        try:self.events.put({'type':'review_transfer_done','cid':cid,'action':action,'path':job()})
        except Exception as e:self.events.put({'type':'review_transfer_done','cid':cid,'action':action,'error':str(e)})
    threading.Thread(target=work,daemon=True).start()

def transfer_done(self,event):
    self._transfer_busy=False;server=self._review_server
    if event.get('error'):server.finish(event['cid'],False,event['error']);return
    path=event['path']
    try:
        if event['action']=='import_task':self._open_existing_batch(path)
        else:
            import sys
            sys.modules[type(self).__module__].open_path(path,select=True)
        self._publish_review(force=True);server.finish(event['cid'],True,('已导入：' if event['action']=='import_task' else '任务包已导出：')+path)
    except Exception as e:server.finish(event['cid'],False,str(e))
