"""下载器：后台线程、分块 .part、重试、取消、哈希复用。

规则（来自 01_制作与验收交接.md 第 10 节）：
- 推荐总并发 3，每文件最多 3 次尝试，有限退避；
- 分块写入同目录 .part，完整且基础检查通过后原子改名；
- 服务器未给总长度时只显示已下载大小，不伪造百分比；
- 未实现 Range 断点续传：取消或失败后从头重下该文件，不在 .part 上追加；
- 复用前检查存在、大小与哈希；变化或损坏只标该素材需重取；
- 取消只停止本批调度与进行中的本批下载，保留已完成文件。
"""

import hashlib
import os
import threading
import time
import urllib.error
import urllib.request
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

from . import validate, asset_reuse
from .model import ST_DECODED, ST_DOWNLOADED, ST_FAILED, ST_IDENTIFIED, ST_PENDING, ST_REUSED

_CHUNK = 262144
DEFAULT_CONCURRENCY = 3
DEFAULT_MAX_ATTEMPTS = 2


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        while True:
            block = fh.read(_CHUNK)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


class DownloadCancelled(Exception):
    pass

class TransferError(Exception):
    def __init__(self,message,permanent=False):
        super().__init__(message)
        self.permanent=permanent


class BatchDownloader:
    """对一个批次的全部资产执行下载/复用/校验。

    progress_cb(event) 从工作线程调用，实现方负责线程安全地转给 GUI。
    event: dict(type=..., task_key=..., ...)
    """

    def __init__(self, tasks, output_root, state,
                 concurrency=DEFAULT_CONCURRENCY, max_attempts=DEFAULT_MAX_ATTEMPTS,
                 deep=False, progress_cb=None, timeout=10, stall_timeout=15, file_timeout=300):
        self.tasks = tasks
        self.output_root = str(output_root)
        self.state = state
        self.concurrency = max(1, int(concurrency))
        self.max_attempts = max(1, int(max_attempts))
        self.deep = deep
        self.progress_cb = progress_cb or (lambda ev: None)
        self.timeout = timeout
        self.stall_timeout = stall_timeout
        self.file_timeout = file_timeout
        self._skipped = set()
        self._cancel = threading.Event()
        self._started_at = None
        self._reuse_index = None
        self._reuse_index_lock = threading.Lock()

    def cancel(self):
        self._cancel.set()

    def skip(self,task_key,asset):
        self._skipped.add((task_key,asset['role'],asset['index']))

    def _get_reuse_index(self):
        """懒加载历史批次复用索引（下载根目录 = 当前批次目录的父目录）。"""
        if self._reuse_index is None:
            with self._reuse_index_lock:
                if self._reuse_index is None:
                    download_root = os.path.dirname(os.path.abspath(self.output_root))
                    self._reuse_index = asset_reuse.build_index(
                        download_root, exclude_dir=self.output_root)
        return self._reuse_index

    def _reuse_from_history(self, task, asset, dest):
        """在历史批次中找同名且内容哈希一致的文件，硬链接到 dest。成功返回复用结果，否则 None。"""
        target_name = os.path.basename(dest)
        candidates = self._get_reuse_index().get(target_name) or []
        if not candidates:
            return None
        for src, expected_sha in candidates:
            if not os.path.isfile(src):
                continue
            try:
                if sha256_file(src) != expected_sha:
                    continue
            except OSError:
                continue
            try:
                check = validate.validate_file(src, deep=self.deep)
                if check.get('status') == ST_FAILED:
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                tmp_link = dest + '.reuse_link'
                if os.path.exists(tmp_link) or os.path.islink(tmp_link):
                    self._safe_remove(tmp_link)
                try:
                    os.link(src, tmp_link)
                except OSError:
                    shutil.copy2(src, tmp_link)
                os.replace(tmp_link, dest)
            except OSError:
                self._safe_remove(locals().get('tmp_link') or '')
                continue
            digest = expected_sha
            key = self.state.task_key(task)
            self._emit({'type': 'file_done', 'task_key': key, 'role': asset['role'],
                        'index': asset['index'], 'status': ST_REUSED,
                        'bytes': os.path.getsize(dest), 'sha256': digest,
                        'validation': check, 'reused': True,
                        'reused_from_history': True, 'error': None})
            self.state.update_asset_record(task, asset, {
                'download_status': ST_REUSED, 'validation_status': check['status'],
                'bytes': os.path.getsize(dest), 'sha256': digest,
                'relative_path': os.path.relpath(dest, self.output_root),
                'validation_detail': check['detail'], 'validation_notes': check['notes'],
                'error': None})
            return {'status': ST_REUSED, 'reused': True, 'reused_from_history': True}
        return None

    def _is_skipped(self,task,asset):
        hidden=self.state.tasks.get(self.state.task_key(task),task).get('task_status','active')!='active'
        return hidden or (self.state.task_key(task),asset['role'],asset['index']) in self._skipped or bool((self.state.get_asset_record(task,asset) or {}).get('skip_download'))

    def _check_cancel(self,task,asset):
        if self._cancel.is_set() or self._is_skipped(task,asset):raise DownloadCancelled('已跳过' if self._is_skipped(task,asset) else '已停止')

    @property
    def cancelled(self):
        return self._cancel.is_set()

    # ------------------------------------------------------------------ run
    def run(self):
        self._started_at = time.monotonic()
        jobs = []
        for task in self.tasks:
            task_dir = os.path.join(self.output_root, self.state.task_dirname(task))
            attach_dir = os.path.join(task_dir, '附件')
            os.makedirs(attach_dir, exist_ok=True)
            self._emit({'type': 'task_started', 'task_key': self.state.task_key(task)})
            for asset in task['assets']:
                if self._is_skipped(task,asset):continue
                dest = os.path.join(attach_dir, self.state.asset_safe_name(task, asset))
                jobs.append((task, asset, dest))
        done = ok = failed = reused = 0
        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            waiting=iter(jobs);active=set()
            def fill():
                while len(active)<self.concurrency and not self.cancelled:
                    job=next(waiting,None)
                    if job is None:break
                    active.add(pool.submit(self._process,*job))
            fill()
            while active:
                finished,_=wait(active,timeout=.1,return_when=FIRST_COMPLETED)
                for fut in finished:
                    active.remove(fut)
                    try:result=fut.result()
                    except Exception as exc:result={'status':ST_FAILED,'error':str(exc)}
                    done+=1
                    if result.get('status')==ST_FAILED:failed+=1
                    elif result.get('reused'):reused+=1
                    else:ok+=1
                fill()
        self._emit({'type': 'batch_done', 'done': done, 'ok': ok,
                    'failed': failed, 'reused': reused,
                    'seconds': round(time.monotonic() - self._started_at, 2)})
        return {'done': done, 'ok': ok, 'failed': failed, 'reused': reused}

    # -------------------------------------------------------------- process
    def _process(self, task, asset, dest):
        key = self.state.task_key(task)
        self._emit({'type': 'file_started', 'task_key': key,
                    'role': asset['role'], 'index': asset['index'],
                    'filename': os.path.basename(dest)})
        if self._cancel.is_set():
            self._emit({'type': 'file_done', 'task_key': key, 'role': asset['role'],
                        'index': asset['index'], 'status': ST_FAILED,
                        'error': '已取消，未开始下载'})
            return {'status': ST_FAILED, 'error': 'cancelled'}

        record = self.state.get_asset_record(task, asset)
        if record and record.get('local_assignment_override'):
            assigned=(Path(self.output_root)/record.get('relative_path','')).resolve()
            root=Path(self.output_root).resolve()
            if assigned==root or not assigned.is_relative_to(root):raise ValueError('本地素材对应路径不在批次内')
            if not assigned.is_file():
                message='手工对应的视频文件缺失，请使用“更换文件”补入'
                self.state.update_asset_record(task,asset,{'download_status':ST_FAILED,'error':message})
                self._emit({'type':'file_done','task_key':key,'role':asset['role'],'index':asset['index'],'status':ST_FAILED,'error':message})
                return {'status':ST_FAILED,'error':message}
            dest=str(assigned)
        # 复用：文件在、哈希与记录一致 -> 不重下。
        if (os.path.isfile(dest) and record and record.get('sha256')
                and (task.get('project') != 't2v' or record.get('download_status') != ST_FAILED)):
            try:
                digest = sha256_file(dest)
            except OSError:
                digest = None
            if digest == record['sha256']:
                check = validate.validate_file(dest)
                self._emit({'type': 'file_done', 'task_key': key, 'role': asset['role'],
                            'index': asset['index'], 'status': ST_REUSED,
                            'bytes': os.path.getsize(dest), 'sha256': digest,
                            'validation': check, 'reused': True,
                            'error': None})
                self.state.update_asset_record(task, asset, {
                    'download_status': ST_REUSED, 'validation_status': check['status'],
                    'bytes': os.path.getsize(dest), 'sha256': digest,
                    'relative_path': os.path.relpath(dest, self.output_root),
                    'validation_detail': check['detail'], 'validation_notes': check['notes'],
                    'error': None})
                return {'status': ST_REUSED, 'reused': True}
            note = '已存在文件与记录哈希不符，重新下载'
            if record.get('local_assignment_override'):
                message='手工对应的文件内容已改变，请使用“更换文件”重新指定'
                self.state.update_asset_record(task,asset,{'download_status':ST_FAILED,'error':message})
                self._emit({'type':'file_done','task_key':key,'role':asset['role'],'index':asset['index'],'status':ST_FAILED,'error':message})
                return {'status':ST_FAILED,'error':message}
            if os.path.isfile(dest):
                note += '（原文件未删除，新内容将按冲突规则处理）'
        else:
            note = None

        # 跨批次复用：当前批次没有、但历史批次有同名同内容文件 -> 硬链接过来，跳过下载。
        # 手工指定素材（local_assignment_override）不走此路径，避免覆盖用户选择。
        is_manual = bool(record and record.get('local_assignment_override'))
        if not os.path.isfile(dest) and not is_manual and not self._cancel.is_set():
            historic = self._reuse_from_history(task, asset, dest)
            if historic:
                return historic

        result = self._download_one(task, asset, dest)
        fallback = asset.get('fallback_url')
        if (task.get('project') == 't2v' and fallback and result.get('status') == ST_FAILED
                and result.get('error') != 'cancelled' and not self._cancel.is_set()
                and not self._is_skipped(task, asset)):
            alternate = {**asset, 'url': fallback}
            result = self._download_one(task, alternate, dest)
        if note and result.get('status') != ST_FAILED:
            result['note'] = note
        return result

    def _download_one(self, task, asset, dest):
        key = self.state.task_key(task)
        url = asset['url']
        last_error = None
        deadline=time.monotonic()+self.file_timeout
        for attempt in range(1, self.max_attempts + 1):
            if self._cancel.is_set():
                self._emit({'type': 'file_done', 'task_key': key, 'role': asset['role'],
                            'index': asset['index'], 'status': ST_FAILED,
                            'error': '已取消'})
                return {'status': ST_FAILED, 'error': 'cancelled'}
            part = dest + '.part'
            try:
                self._check_cancel(task,asset)
                started = time.monotonic()
                info=self._fetch_isolated(task,asset,part,deadline)
                type_ok,type_msg=validate.content_type_ok(info.get('content_type',''))
                if not type_ok:raise TransferError(type_msg,permanent=True)
                count=info['bytes']
                self._check_cancel(task,asset)
                os.replace(part, dest)
                digest = sha256_file(dest)
                check = validate.validate_file(dest, deep=self.deep)
                seconds = round(time.monotonic() - started, 2)
                if check['status'] == ST_FAILED:
                    self._emit({'type': 'file_done', 'task_key': key, 'role': asset['role'],
                                'index': asset['index'], 'status': ST_FAILED,
                                'error': check['detail'], 'bytes': count, 'sha256': digest,
                                'validation': check, 'attempt': attempt})
                    self.state.update_asset_record(task, asset, {
                        'download_status': ST_FAILED, 'validation_status': ST_FAILED,
                        'bytes': count, 'sha256': digest,
                        'relative_path': os.path.relpath(dest, self.output_root),
                        'error': check['detail'],
                        'validation_detail': check['detail'],
                        'validation_notes': check['notes']})
                    return {'status': ST_FAILED, 'error': check['detail']}
                self._emit({'type': 'file_done', 'task_key': key, 'role': asset['role'],
                            'index': asset['index'], 'status': check['status'],
                            'bytes': count, 'sha256': digest, 'seconds': seconds,
                            'validation': check, 'attempt': attempt, 'error': None})
                self.state.update_asset_record(task, asset, {
                    'download_status': ST_DOWNLOADED, 'validation_status': check['status'],
                    **({'downloaded_url': url} if task.get('project') == 't2v' else {}),
                    'bytes': count, 'sha256': digest, 'seconds': seconds,
                    'relative_path': os.path.relpath(dest, self.output_root),
                    'validation_detail': check['detail'], 'validation_notes': check['notes'],
                    'error': None})
                return {'status': check['status'], 'bytes': count, 'sha256': digest}
            except DownloadCancelled:
                self._safe_remove(part)
                skipped=self._is_skipped(task,asset)
                self.state.update_asset_record(task,asset,{'download_status':ST_FAILED,'error':'已跳过，可稍后单独重试' if skipped else '已停止，可稍后重试','skip_download':skipped,'library_skip':self.state.tasks.get(self.state.task_key(task),task).get('task_status','active')!='active'})
                self._emit({'type': 'file_done', 'task_key': key, 'role': asset['role'],
                            'index': asset['index'], 'status': ST_FAILED,
                            'error': '已跳过' if skipped else '已停止'})
                return {'status': ST_FAILED, 'error': 'cancelled'}
            except Exception as exc:
                last_error = self._describe_error(exc)
                self._safe_remove(part)
                self._emit({'type': 'file_retry', 'task_key': key, 'role': asset['role'],
                            'index': asset['index'], 'attempt': attempt,
                            'error': last_error})
                if getattr(exc,'permanent',False) or time.monotonic()>=deadline:break
                if attempt < self.max_attempts:
                    self._cancel.wait(min(2 ** attempt, 4))
        self._emit({'type': 'file_done', 'task_key': key, 'role': asset['role'],
                    'index': asset['index'], 'status': ST_FAILED,
                    'error': last_error, 'attempt': attempt})
        self.state.update_asset_record(task, asset, {
            'download_status': ST_FAILED, 'validation_status': ST_FAILED,
            'error': last_error})
        return {'status': ST_FAILED, 'error': last_error}

    def _fetch_isolated(self,task,asset,part,deadline):
        # A blocked DNS/connect/read can be killed without locking the UI or
        # waiting for urllib's platform-specific socket timeout behavior.
        descriptor,path=tempfile.mkstemp(prefix='.r2v-transfer-',suffix='.json',dir=os.path.dirname(part))
        request_path=Path(path);result_path=Path(path+'.result');headers_path=Path(path+'.headers');child=None
        try:
            with os.fdopen(descriptor,'w',encoding='utf-8') as stream:
                json.dump({'url':asset['url'],'part':part,'timeout':self.timeout},stream)
            if getattr(sys,'frozen',False):command=[sys.executable,'--download-worker',path]
            else:command=[sys.executable,str(Path(__file__).with_name('download_worker.py')),path]
            child=subprocess.Popen(command,creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
            last_bytes=-1;last_change=time.monotonic();last_emit=0;info={}
            while True:
                self._check_cancel(task,asset)
                now=time.monotonic()
                count=os.path.getsize(part) if os.path.isfile(part) else 0
                if count!=last_bytes:last_bytes=count;last_change=now
                if now>=deadline or now-last_change>=self.stall_timeout:
                    raise TransferError('下载长时间无响应，已跳过本次尝试')
                metadata=result_path if result_path.is_file() else headers_path
                if metadata.is_file():
                    try:info=json.loads(metadata.read_text(encoding='utf-8'))
                    except (OSError,ValueError):pass
                if now-last_emit>=.25:
                    self._emit({'type':'file_progress','task_key':self.state.task_key(task),'role':asset['role'],'index':asset['index'],'bytes':count,'total':info.get('total')})
                    last_emit=now
                if child.poll() is not None:
                    if result_path.is_file():info=json.loads(result_path.read_text(encoding='utf-8'))
                    if not info.get('complete'):raise TransferError('下载进程未正常完成')
                    if not info.get('ok'):raise TransferError(info.get('error','下载失败'),info.get('permanent',False))
                    return info
                self._cancel.wait(.1)
        finally:
            if child is not None and child.poll() is None:
                child.terminate()
                try:child.wait(timeout=2)
                except subprocess.TimeoutExpired:child.kill();child.wait()
            for temporary in (request_path,result_path,headers_path,Path(str(result_path)+'.tmp'),Path(str(headers_path)+'.tmp')):
                self._safe_remove(str(temporary))

    @staticmethod
    def _safe_remove(path):
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _describe_error(exc):
        if isinstance(exc, urllib.error.HTTPError):
            return 'HTTP %s：%s' % (exc.code, exc.reason)
        if isinstance(exc, urllib.error.URLError):
            return '网络错误：%s' % (exc.reason or exc)
        if isinstance(exc, TimeoutError):
            return '连接超时'
        return '%s：%s' % (type(exc).__name__, exc)

    def _emit(self, event):
        try:
            self.progress_cb(event)
        except Exception:
            pass
