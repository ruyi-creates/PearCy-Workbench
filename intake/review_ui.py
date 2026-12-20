"""桌面收取器与本机核对页之间的桥接，只在Tk主线程访问控件。"""
import hashlib
import json
import math
import re
import os
import stat
import time
import webbrowser
import subprocess
import sys
from . import identity
from .model import (ROLE_IMAGE, ROLE_VIDEO, ROLE_AUDIO, ROLE_TARGET, ST_FAILED,
                    ST_MISSING, ST_PENDING)
from .review import ReviewServer


def _provenance_brief(provenance):
    """来源坐标摘要：列号、表头、规则、原值长度与前 80 字。

    快照每 100ms 发一次，不能带整篇正文；要看完整原值走 provenance_detail。
    """
    if not isinstance(provenance,dict):return None
    fields={}
    for name,item in ((provenance.get('fields') or {}).items()):
        if not isinstance(item,dict):continue
        raw=str(item.get('raw') or '')
        fields[name]={'column':item.get('column'),'column_index':item.get('column_index'),
                      'header':item.get('header') or '','rule':item.get('rule') or '',
                      'raw_len':len(raw),'raw_preview':raw[:80]}
    return {'record':provenance.get('record') or {},'fields':fields,
            'remapped':bool(provenance.get('remapped'))}


def section_storage_key(task_key,alternate):
    """工作稿存储键：主工作稿与备用工作稿必须落在不同键上，切换不得互相覆盖。"""
    return task_key+(':alternate' if alternate else '')


def store_t2v_opinion(task,opinion):
    """T2V 质检意见写入任务自身字段（不是 R2V 的整页质检稿）。"""
    if task.get('project')!='t2v':
        raise ValueError('本题不是 T2V，质检意见请使用整页质检入口')
    if not isinstance(opinion,str):
        raise ValueError('质检意见格式无效')
    if len(opinion)>200_000:
        raise ValueError('质检意见过长')
    task['t2v_quality_opinion']=opinion
    return opinion

class ReviewMixin:
    def _ensure_review(self):
        if getattr(self,'_review_server',None) is None:
            from .task_library import restore_pending
            restore_pending(self)
            self._review_server=ReviewServer(self.events)
            def _read_clipboard_on_main():
                import threading
                from .rich_clipboard import read_clipboard
                if threading.current_thread() is threading.main_thread():
                    return read_clipboard()
                done=threading.Event()
                box={}
                def _run():
                    try: box['data']=read_clipboard()
                    except Exception: box['data']={'text':'','html':''}
                    finally: done.set()
                try:
                    self.root.after(0,_run)
                    if done.wait(timeout=1.5):
                        return box.get('data') or {'text':'','html':''}
                except Exception:
                    pass
                return read_clipboard()
            self._review_server.clipboard_reader=_read_clipboard_on_main
            self._review_drafts={}
            self._review_draft_root=None
            self._review_sections={}
            self._review_sections_root=None
            self._review_section_runs={}
            self._review_section_runs_root=None
            self._review_markers={}
            self._marker_root=None
            self._r2v_drafts={}
        self._publish_review(force=True)
        return self._review_server

    def _open_review(self, task=None, asset=None):
        if task and self.tree.exists(identity.task_key(task)):
            self.tree.selection_set(identity.task_key(task))
        try:
            server=self._ensure_review()
            opened=False
            if sys.platform.startswith('win'):
                candidates=[]
                for key in ('ProgramFiles(x86)','ProgramFiles','LOCALAPPDATA'):
                    parent=os.environ.get(key,'')
                    if parent:
                        candidates.extend([os.path.join(parent,'Microsoft','Edge','Application','msedge.exe'),os.path.join(parent,'Google','Chrome','Application','chrome.exe')])
                browser=next((p for p in candidates if os.path.isfile(p)),None)
                if browser:
                    subprocess.Popen([browser,'--app='+server.url,'--new-window','--window-size=1440,950'])
                    opened=True
            if not opened:opened=webbrowser.open(server.url,new=0,autoraise=True)
            self._set_status('核对工作台已打开：目标与参考并排、原声播放、点击稿件时间戳定位。')
            return bool(opened)
        except Exception as exc:
            self._set_status('核对工作台未打开：%s'%exc,'#ae4054')

    def _launch_workspace(self):
        self.root.withdraw()
        if not self._open_review():
            from tkinter import messagebox
            server=self._ensure_review()
            messagebox.showerror('PearCy 工具台 启动',
                '新版工作台未能自动打开。请在浏览器输入：\n'+server.url,
                parent=self.root)

    def _draft_path(self):
        return os.path.join(self.current_batch_dir,'_r2v_review_drafts.json') if self.current_batch_dir else None

    def _load_review_drafts(self):
        path=self._draft_path()
        if path==getattr(self,'_review_draft_root',None):return
        self._review_draft_root=path
        self._review_drafts={}
        if path and os.path.isfile(path):
            try:
                with open(path,encoding='utf-8') as f:data=json.load(f)
                if isinstance(data,dict):self._review_drafts={str(k):v for k,v in data.items() if isinstance(v,str)}
            except (OSError,ValueError):pass

    def _sections_path(self):
        return os.path.join(self.current_batch_dir,'_r2v_review_sections.json') if self.current_batch_dir else None

    def _machine_sections(self, task):
        from .parser import split_tv2_sections
        base=task.get('tv2_sections')
        if base is None:
            base=split_tv2_sections(task.get('machine_annotation') or '')['sections']
        return base or {}

    def _work_sections_for(self, task, alternate=False, mode=''):
        """当前可见槽位的六栏值 + 是否已保存过。

        与前端 sectionValues() 同一口径（含槽位）：
        - 该槽保存过 → 用保存值（空也算，那是用户清空的结果）；
        - 没保存过且当前是 markc 稿 → 以标注稿为底稿；
        - 其余没保存过 → 机标。

        就地修正必须以「用户正在看的那一槽」为基准：读错槽会出现
        「预览说场景不变、可见稿却没动」或「改的是另一槽」。
        """
        from .parser import TV2_SECTIONS
        tid=identity.task_key(task)
        self._load_review_sections()
        saved=self._review_sections.get(section_storage_key(tid,alternate))
        if isinstance(saved,dict):
            return ({name:(saved.get(name) if isinstance(saved.get(name),str) else '')
                     for name in TV2_SECTIONS},True)
        if mode=='markc':
            # 质检稿未初始化时以「标注工作稿」为底稿（前端 annotatedValues）。
            # 标注稿所在槽随来源变化：有人标原稿时它被挤到备用槽，无机标时在主槽。
            # 写死主槽会让「有人标→质检稿」读到自己那份空槽，对照便失真。
            annotate_alternate=bool(task.get('mark_c_sections'))
            annotate=self._review_sections.get(
                section_storage_key(tid,annotate_alternate))
            base=annotate if isinstance(annotate,dict) else self._machine_sections(task)
        else:
            base=self._machine_sections(task)
        return ({name:((base or {}).get(name) or '') for name in TV2_SECTIONS},False)

    def _slot_is_alternate(self, task, mode):
        """前端 isAlternate() 的服务端口径：有标C 原稿时标注稿落备用槽，否则质检稿落备用槽。

        与前端完全一致：`mark_c_sections ? docMode==='sections' : docMode==='markc'`。
        不对 docMode 取值设白名单：前端会把锁定的快照原样发来，多一种模式就把它
        整题拒绝，反而制造「弹窗打不开」的假故障。未知模式一律按主槽处理，
        前端若真的传错槽位，下面的 alternate 比对会明确拒绝。
        """
        has_markc=bool(task.get('mark_c_sections'))
        return (mode=='sections') if has_markc else (mode=='markc')

    def _merge_section_runs(self, task, alternate, current, current_runs, next_sections, written):
        """只重算被写入栏位的颜色，其余栏位连色块一起原样保留。

        飞书正文色是逐片段记的：整篇重生成 plain_runs 会把「没动的字段」
        和「人工保留的字段」一起刷成黑色，用户看到的就是「换个列颜色全丢了」。
        """
        from .parser import TV2_SECTIONS
        from .rich_text import plain_runs, validate_runs
        try:
            base=validate_runs(current,current_runs)
        except Exception:
            base=plain_runs(current)
        fresh=plain_runs(next_sections)
        merged={}
        for name in TV2_SECTIONS:
            if name in written:
                merged[name]=fresh.get(name,[])
            else:
                merged[name]=base.get(name,[])
        return merged

    def _load_review_sections(self):
        path=self._sections_path()
        if path==getattr(self,'_review_sections_root',None):return
        self._review_sections_root=path
        self._review_sections={}
        if path and os.path.isfile(path):
            try:
                with open(path,encoding='utf-8') as f:data=json.load(f)
                if isinstance(data,dict):
                    self._review_sections={str(k):v for k,v in data.items()
                                           if isinstance(v,dict)}
            except (OSError,ValueError):pass

    def _validate_review_sections(self, task, sections):
        from .parser import TV2_SECTIONS
        if task.get('project')!='t2v':raise ValueError('六章核对稿只适用于 T2V 题目')
        if not self.current_batch_dir:raise ValueError('先开始收取，建立本题保存目录')
        if not isinstance(sections,dict):raise ValueError('核对稿格式无效')
        cleaned={name:('' if not isinstance(sections.get(name),str) else sections[name])
                 for name in TV2_SECTIONS}
        if sum(len(v) for v in cleaned.values())>1_000_000:raise ValueError('核对稿过长')
        return cleaned

    def _section_runs_path(self):
        return os.path.join(self.current_batch_dir,'_r2v_review_section_runs.json') if self.current_batch_dir else None

    def _load_review_section_runs(self):
        path=self._section_runs_path()
        if path==getattr(self,'_review_section_runs_root',None):return
        self._review_section_runs_root=path
        self._review_section_runs={}
        if path and os.path.isfile(path):
            try:
                with open(path,encoding='utf-8') as f:data=json.load(f)
                if isinstance(data,dict):
                    self._review_section_runs={str(k):v for k,v in data.items()
                                               if isinstance(v,dict)}
            except (OSError,ValueError):pass

    def _save_review_sections(self, task, sections, runs=None, alternate=False, restore=False):
        from .task_library import atomic_json
        from pathlib import Path
        from .rich_text import plain_runs, validate_runs
        cleaned = self._validate_review_sections(task, sections)
        cleaned_runs = validate_runs(cleaned, runs) if runs is not None else plain_runs(cleaned)
        self._load_review_sections()
        self._load_review_section_runs()
        key = section_storage_key(identity.task_key(task), alternate)
        updated = {**self._review_sections, key: cleaned}
        updated_runs = {**self._review_section_runs, key: cleaned_runs}
        previous_runs = self._review_section_runs.get(key)
        previous_sections = self._review_sections.get(key)
        if previous_sections is not None and (previous_sections, previous_runs) != (cleaned, cleaned_runs):
            from . import recovery
            recovery.checkpoint_version(self.current_batch_dir, 'sections', key,
                                        {'sections': previous_sections,
                                         'runs': previous_runs or plain_runs(previous_sections)},
                                        force=restore)
        # 先写颜色再写正文；加载时会校验两者拼接一致，异常记录不会冒充有效颜色。
        atomic_json(Path(self._section_runs_path()), updated_runs)
        try:
            atomic_json(Path(self._sections_path()), updated)
        except Exception:
            # 正文没落盘，颜色也不能留下：否则重开后是「新色配旧文」，
            # 校验不过又被当纯黑，看起来像颜色被重置。
            rollback = dict(updated_runs)
            if previous_runs is None:
                rollback.pop(key, None)
            else:
                rollback[key] = previous_runs
            try:
                atomic_json(Path(self._section_runs_path()), rollback)
            except Exception:
                pass
            raise
        self._review_sections = updated
        self._review_section_runs = updated_runs
        return cleaned

    def _restore_slot(self, task, alternate, sections, runs):
        """把某个槽位恢复成给定内容（不存在则删掉该键）。

        就地修正要「全成或全不成」：任务、正文、颜色、历史任一步失败，
        已经落盘的那一半必须能回到原样，不能只保留一部分。
        """
        from .task_library import atomic_json
        from pathlib import Path
        self._load_review_sections()
        self._load_review_section_runs()
        key = section_storage_key(identity.task_key(task), alternate)
        updated = dict(self._review_sections)
        updated_runs = dict(self._review_section_runs)
        if sections is None:updated.pop(key, None)
        else:updated[key] = sections
        if runs is None:updated_runs.pop(key, None)
        else:updated_runs[key] = runs
        atomic_json(Path(self._section_runs_path()), updated_runs)
        atomic_json(Path(self._sections_path()), updated)
        self._review_sections = updated
        self._review_section_runs = updated_runs

    def _reset_target_assets(self, task):
        """目标视频换 URL 后才重置下载记录：旧文件的 size/fileId/ready 已不对应新地址。

        URL 没变时不会走到这里——那不叫修正，不能顺手把已就绪素材打回待下载。
        """
        if self.state is None:return
        for asset in task.get('assets') or []:
            if asset.get('role')!=ROLE_TARGET:continue
            try:
                self.state.update_asset_record(task,asset,{
                    'source_url':asset.get('url',''),'download_status':ST_PENDING,
                    'relative_path':'','error':'','skip_download':False,
                    'imported_local':False})
            except Exception:
                # 记录层异常不阻断修正本身：素材会按「本地缺失」重新拉取。
                pass

    def _set_tv2_machine(self, task, text):
        from .parser import split_tv2_sections
        from .task_library import atomic_json
        from pathlib import Path
        from client_paths import data_dir
        if task.get('project') != 't2v' or (task.get('machine_annotation') or '').strip():
            raise ValueError('只可为缺少机标的 T2V 题目补录原文')
        if not isinstance(text, str) or not text.strip() or len(text) > 1_000_000:
            raise ValueError('请粘贴有效的机标原文')
        split = split_tv2_sections(text)
        if len(split['missing']) == len(split['sections']):
            raise ValueError('机标至少需要一个可识别的 ## 六章标题')
        issues = [item for item in task.get('issues', [])
                  if not item.get('code', '').startswith('TV2_SECTION_')]
        if split['duplicates'] or split['missing'] or split['prefix'].strip() or split['extras']:
            issues.append({'code': 'TV2_SECTION_REVIEW', 'severity': 'warn',
                           'message': '机标存在缺章、重复或额外内容，请对照原文核对六栏。'})
        fields = {'machine_annotation': split['source'], 'tv2_sections': split['sections'],
                  'issues': issues}
        old = {key: task.get(key) for key in fields}
        task.update(fields)
        try:
            if self.state:
                self.state.register_task(task)
                self.state.save()
            else:
                atomic_json(Path(data_dir()) / 'pending-tasks.json', self.tasks)
        except Exception:
            task.update(old)
            raise

    def _tv2_archive_rows(self):
        """本批所有 T2V 题的六章稿：优先人工已修订，未修订的用机标预填。"""
        from .parser import TV2_SECTIONS, split_tv2_sections
        self._load_review_sections()
        rows=[]
        for task in self.tasks:
            if task.get('project')!='t2v':continue
            key=identity.task_key(task)
            saved=self._review_sections.get(key)
            if saved is None:
                base=task.get('tv2_sections') or split_tv2_sections(
                    task.get('machine_annotation') or '')['sections']
                saved={name:base.get(name,'') for name in TV2_SECTIONS}
            rows.append((task['sample_id'],saved))
        return rows

    def _write_tv2_archive(self):
        from . import export
        if not self.current_batch_dir:raise ValueError('先开始收取，建立本题保存目录')
        rows=self._tv2_archive_rows()
        return export.write_tv2_archive(self.current_batch_dir,rows),len(rows)

    def _load_markers(self):
        path=os.path.join(self.current_batch_dir,'_r2v_review_markers.json') if self.current_batch_dir else None
        if path==getattr(self,'_marker_root',None):return
        self._marker_root=path;self._review_markers={}
        if path and os.path.isfile(path):
            try:
                with open(path,encoding='utf-8') as f:data=json.load(f)
                if isinstance(data,dict):
                    for key,value in data.items():
                        try:self._review_markers[str(key)]=self._validate_markers(value)
                        except ValueError:continue
            except (OSError,ValueError):pass

    @staticmethod
    def _validate_markers(items):
        if not isinstance(items,list) or len(items)>2000:raise ValueError('时间点格式不正确或数量过多')
        result=[];ids=set()
        for m in items:
            if not isinstance(m,dict):raise ValueError('时间点格式不正确')
            t=m.get('time');key=m.get('id');kind=m.get('kind');note=m.get('note','')
            if isinstance(t,bool) or not isinstance(t,(float,int)) or not math.isfinite(t) or not 0<=t<=86400:raise ValueError('时间点必须是有效秒数')
            if not isinstance(key,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',key) or key in ids:raise ValueError('时间点编号不正确')
            if kind not in ('cut','scene','action','note','sound','motion','factor') or not isinstance(note,str) or len(note)>200:raise ValueError('时间点类别或备注不正确')
            color=m.get('color')
            if color is not None and color not in ('#138473','#b57a13','#7852bc','#c04462','#2873bc','#7b8493'):raise ValueError('标记颜色不正确')
            entry={'id':key,'time':round(t,3),'kind':kind,'note':note}
            end=m.get('end')
            if end is not None:
                if isinstance(end,bool) or not isinstance(end,(int,float)) or not math.isfinite(end) or not t<end<=86400:raise ValueError('结束时间须晚于起点且为有效秒数')
                entry['end']=round(end,3)
            if color is not None:entry['color']=color
            ids.add(key);result.append(entry)
        return sorted(result,key=lambda m:m['time'])

    def _review_download_busy(self):
        # worker_done may lag behind the thread exit until Tk handles its event.
        # Either signal is enough to reject a duplicate start without toggling it.
        worker=getattr(self,'worker',None)
        return not getattr(self,'worker_done',True) or bool(worker and worker.is_alive())

    def _review_download_status(self,tasks):
        if getattr(self,'_transfer_busy',False):return 'importing','正在处理本地文件，可继续查看其他任务。'
        busy=self._review_download_busy()
        parsing=bool(getattr(self,'_parse_running',False) or getattr(self,'_parse_queue',None))
        if getattr(self,'_review_stop_requested',False) and not busy:
            self._review_stop_requested=False
            self._review_download_notice='已停止抓取，已下载文件保留，可继续抓取缺失素材。'
        if busy:
            if getattr(self,'_review_stop_requested',False):
                return 'stopping','正在停止，等待当前文件结束；已下载文件保留。'
            ready=sum(t['ready'] for t in tasks);total=sum(t['total'] for t in tasks)
            return 'downloading','正在抓取，已下载 %d/%d 份素材。'%(ready,total)
        if parsing:return 'parsing','任务正在识别，完成后即可抓取。'
        error=getattr(self,'_review_download_error','')
        if error:return 'error',error
        failures=sum(a.get('status_code')==ST_FAILED and not a['ready'] and not a.get('skipped') for t in tasks for a in t['assets'])
        if failures:return 'error','有 %d 份素材下载失败，可重试；已下载文件保留。'%failures
        auto_skipped_assets=[a for t in tasks for a in t['assets'] if a.get('auto_skipped') and not a['ready']]
        if auto_skipped_assets:
            hosts=list(dict.fromkeys(a.get('host') for a in auto_skipped_assets if a.get('host')))
            return 'error','有 %d 份素材主机不可达（%s，内网域名或需连 VPN）；可直接拖入本地文件，连网后点「重试」。'%(
                len(auto_skipped_assets),'、'.join(hosts[:2]) or '未知主机')
        skipped=sum(bool(a.get('skipped')) and not a.get('auto_skipped') and not a['ready'] for t in tasks for a in t['assets'])
        if skipped:return 'partial','已跳过 %d 份素材，可继续核对、编辑和复制已下载内容。'%skipped
        if tasks and all(t['ready']==t['total'] for t in tasks):return 'ready','素材已全部下载，可直接查看或复制。'
        # §5.1 解析成功 ≠ 素材就绪：只说「已识别任务，素材待下载」，不得显示完成。
        if tasks:
            ready=sum(t['ready'] for t in tasks);total=sum(t['total'] for t in tasks)
            return 'idle','已识别 %d 个任务，素材待下载（共 %d 份，已就绪 %d 份）。'%(len(tasks),total,ready)
        return 'idle',getattr(self,'_review_download_notice','') or '等待抓取，已下载素材会保留。'

    def _review_download_control(self,intent):
        if getattr(self,'_transfer_busy',False):raise ValueError('正在制作或导入任务包，请完成后再抓取')
        if intent not in ('start','stop'):raise ValueError('抓取操作必须明确为开始或停止')
        busy=self._review_download_busy()
        if intent=='stop':
            self._review_download_error=''
            if not busy:
                return '当前没有正在进行的抓取，已下载素材保留。'
            if not getattr(self,'_review_stop_requested',False):
                self._cancel_intake()
                self._review_stop_requested=True
            return '正在停止网络传输，已完成素材保留，可继续操作。'
        if busy:
            if getattr(self,'_review_stop_requested',False):
                raise ValueError('正在停止抓取，请等待停止完成后再开始')
            return '本批正在抓取，重复点击不会取消或重复启动。'
        if getattr(self,'_parse_running',False) or getattr(self,'_parse_queue',None):
            raise ValueError('任务仍在识别，识别完成后再抓取；现有输入已保留。')
        if not self.tasks:raise ValueError('先粘贴任务并填写行号')
        output=self.out_entry.get().strip()
        if not output:
            from pathlib import Path
            output=str(Path.home()/'Downloads'/'R2V素材')
            self._set_out_path(output)
        if os.path.exists(output) and not os.path.isdir(output):raise ValueError('下载路径不是文件夹，请在更多中重新选择下载目录。')
        # Downloads are isolated by task_uid and folder, including revised samples.
        # 行号可选，不强制拦截未绑行号或已归档/回收站任务的下载启动。
        try:os.makedirs(output,exist_ok=True)
        except OSError as exc:raise ValueError('无法创建下载目录：%s'%exc) from exc
        self._review_stop_requested=False
        self._review_download_error=''
        self._review_download_notice=''
        self._all_assets_already_ready=False
        self._start_intake(confirm_unbound=False)
        if not self._review_download_busy():
            if getattr(self,'_all_assets_already_ready',False):
                return '全部素材已在本地就绪，无需重复下载。'
            raise ValueError('抓取未启动，请检查下载目录或任务信息；已下载文件未改动。')
        return '已开始抓取，可继续切换任务和复制已下载素材。'

    def _published_section_runs(self, task, sections, alternate=False):
        if not isinstance(sections,dict):return None
        from .rich_text import plain_runs, validate_runs
        runs=self._review_section_runs.get(identity.task_key(task) + (':alternate' if alternate else ''))
        if runs is None:return plain_runs(sections)
        try:return validate_runs(sections,runs)
        except ValueError:return plain_runs(sections)

    def _publish_review(self,force=False):
        server=getattr(self,'_review_server',None)
        if not server:return
        from .parser import split_tv2_sections
        from . import r2v_quality
        # P2-D：先做限频判断，再读质检记录，避免事件循环每 100ms 重复读整份文件。
        now=time.monotonic()
        if not force and now-getattr(self,'_review_published',0)<.5:return
        # P1-A：逐题容错加载；坏题只记录，不阻断健康题与进度发布。
        quality_documents,quality_issues,quality_fatal=r2v_quality.load_report(self.current_batch_dir)
        self._quality_load_issues=quality_issues
        self._quality_load_fatal=quality_fatal
        self._review_published=now
        from .row_identity import sync_pending
        sync_pending(self)
        self._load_review_drafts()
        self._load_review_sections()
        self._load_review_section_runs()
        self._load_markers()
        from . import markc, t2v_draft
        ai_drafts=t2v_draft.load(self.current_batch_dir)
        roles={ROLE_IMAGE:'image',ROLE_VIDEO:'video',ROLE_AUDIO:'audio',ROLE_TARGET:'target_video'}
        from .media_assignment import sync
        for item in self.tasks:
            if 'video_review_pending' in item:sync(self,item)
        from .reference_management import read as read_references
        reference_state=read_references(self.current_batch_dir)
        tasks=[];files={}
        for task in self.tasks:
            tid=identity.task_key(task);assets=[];role_counts={}
            for a in task['assets']:
                aid='%s#%s'%(a['role'],a['index'])
                role_counts[a['role']]=role_counts.get(a['role'],0)+1
                role_ordinal=role_counts[a['role']]
                path=self._asset_full_path(task,a) if self.state else None
                size=0;version=''
                try:
                    info=os.stat(path) if path else None
                    ready=bool(info and stat.S_ISREG(info.st_mode) and info.st_size>0)
                    if ready:
                        size=info.st_size
                        from .media_assignment import version as media_version
                        version=media_version(info,self.state.get_asset_record(task,a) if self.state else None)
                except OSError:ready=False
                rec=self.state.get_asset_record(task,a) if self.state else None
                code=self.state.real_status(task,a) if self.state else 'pending'
                asset_error=str((rec or {}).get('error') or '') if not ready else ''
                auto_skipped=bool((rec or {}).get('auto_skipped')) or (
                    bool((rec or {}).get('skip_download')) and '无法连接主机' in asset_error
                )
                asset_status=('已导入' if (rec or {}).get('imported_local') else '已下载') if ready else '主机不可达' if auto_skipped else '已跳过' if (rec or {}).get('skip_download') else '下载失败' if code==ST_FAILED else '本地文件缺失' if code==ST_MISSING else '待下载'
                from urllib.parse import urlsplit
                from .parser import _basename
                source_host=urlsplit(a.get('url','')).hostname or ''
                source_site='飞书' if source_host=='feishu.cn' or source_host.endswith('.feishu.cn') else '浏览器'
                fid=hashlib.sha256((tid+'|'+aid).encode()).hexdigest()[:32]
                if ready:files[fid]=os.path.abspath(path)
                assets.append({'id':aid,'fileId':fid,'role':roles[a['role']],'index':a['index'],'role_index':role_ordinal,'label':self._tag(a),
                    'ready':ready,'status':asset_status,'status_code':code,'error':asset_error,'skipped':bool((rec or {}).get('skip_download')),
                    'auto_skipped':auto_skipped,'host':source_host,
                    'name':(rec or {}).get('local_filename') or (_basename(a['url']) if not os.path.splitext(a.get('original_filename',''))[1] else os.path.basename(path) if path else a.get('original_filename','')),'source_name':_basename(a['url']),'source_site':source_site,
                    'size':size,'version':version})
            ref_config=reference_state.get(tid,{})
            deleted_assets=[a for a in assets if a['id'] in ref_config.get('deleted',[])]
            assets=[a for a in assets if a['id'] not in ref_config.get('deleted',[])]
            ref_order={key:i for i,key in enumerate(ref_config.get('order',[]))}
            assets.sort(key=lambda a: (-1 if a['role']=='target_video' else ref_order.get(a['id'],len(ref_order))))
            duration_record=self._load_durations().get(tid,{})
            target_asset=next((a for a in assets if a['role']=='target_video' and a['ready']),None)
            duration=duration_record.get('duration') if target_asset and all(duration_record.get(k)==target_asset.get(k) for k in ('fileId','version','size')) else None
            shared=markc.shared_sections(task.get('mark_c_sections'),self._review_sections.get(tid))
            tasks.append({'duration':duration,'id':tid,'row':task.get('original_row'),'display':task.get('display_id',''),'task_status':task.get('task_status','active'),'folder':str(self._task_dir(task)) if self.current_batch_dir else '',
                'row_sync_note':task.get('row_sync_note',''),'row_folder_pending':bool(task.get('row_folder_pending')),
                'intake_note':task.get('intake_note',''),
                'deleted_assets':deleted_assets,'sample':task['sample_id'],'machine':task.get('machine_annotation','') or '',
                'project':task.get('project','r2v'),'tv2_meta':task.get('tv2_meta'),
                'section_warnings':[identity.issue_message(task, i['message']) for i in task.get('issues', [])
                                    if i.get('code', '').startswith('TV2_SECTION_')],
                'draft':self._review_drafts.get(tid,''),
                'alternate_sections':self._review_sections.get(tid+':alternate'),
                'alternate_runs':self._published_section_runs(task,self._review_sections.get(tid+':alternate'),True),
                # 「从未初始化」与「保存过但被清空」必须能区分：前者要从底稿深拷贝，后者必须保持空。
                # 只靠 sections/alternate_sections 的取值分不开（空 dict 也算已保存），故单列标志位。
                'sections_saved':tid in self._review_sections,
                'alternate_saved':(tid+':alternate') in self._review_sections,
                # 原有存档继续用于本行的默认工作模式。
                'sections':shared,
                'section_runs':self._published_section_runs(task,shared),
                'machine_sections':(task.get('tv2_sections') if task.get('tv2_sections') is not None
                                    else (split_tv2_sections(task.get('machine_annotation') or '')['sections']
                                          if task.get('project')=='t2v' else None)),
                'quality_document':quality_documents.get(tid),
                'existing_caption':task.get('existing_caption','') or '',
                # T2V 语义表：4 v1 只读来源、6 v2 独立人标来源、质检意见独立字段。
                't2v_v1_fields':task.get('t2v_v1_fields'),
                't2v_v2_fields':task.get('t2v_v2_fields'),
                't2v_quality_opinion':task.get('t2v_quality_opinion','') or '',
                't2v_work_mode':task.get('t2v_work_mode'),
                'mark_c_sections':task.get('mark_c_sections'),
                # §3.4 来源坐标（摘要）与 §4.3 当前映射：界面可追溯，完整原值按需取。
                'provenance':_provenance_brief(task.get('provenance')),
                'remap_columns':task.get('remap_columns'),
                'ai_draft':(ai_drafts.get(tid) or {}).get('sections'),
                'view':self._load_view(tid),'markers':self._review_markers.get(tid,[]),'ready':sum(a['ready'] for a in assets),'total':len(assets),'assets':assets})
        selected=self._selected_task()
        download_state,download_message=self._review_download_status(tasks)
        archived=[t for t in tasks if t['task_status']=='archived'];trashed=[t for t in tasks if t['task_status']=='trashed'];tasks=[t for t in tasks if t['task_status']=='active']
        selected_key=identity.task_key(selected) if selected and selected.get('task_status','active')=='active' else tasks[0]['id'] if tasks else None
        server.publish({'ui_protocol':270,'tasks':tasks,'archived_tasks':archived,'trashed_tasks':trashed,'selected':selected_key,'download_dir':self.out_entry.get().strip(),'transferring':bool(getattr(self,'_transfer_busy',False)),
                        'ingest_result':getattr(self,'_review_ingest_result',None),
                        'quality_issues':getattr(self,'_quality_load_issues',[]),
                        'quality_fatal':getattr(self,'_quality_load_fatal',None),
                        'recovery_pending':self._recovery_pending(),
                        'busy':self._review_download_busy(),'parsing':self._parse_running,
                        'download_state':download_state,'download_message':getattr(self,'_startup_notice','') or download_message,
                        # DL-01 诊断契约：真实动作、start 的返回/异常、worker 状态。
                        'last_action':getattr(self,'_last_action',None),
                        'start_response':getattr(self,'_start_response',None),
                        'worker':self._worker_state()},files)

    def _flush_pending_saves(self, task):
        """P1-C 保存屏障：离题/切批次/归档/导出/退出前统一检查。

        恢复日志里有本任务未清理的检查点，说明还有编辑没落盘；此时拒绝继续，
        并明确告诉用户是哪一题、哪一类内容没保存，避免把未保存内容藏进不可见题目。
        返回提示文本；有未落盘内容时抛 ValueError 阻止后续动作。
        """
        from . import recovery
        if not self.current_batch_dir:
            return '尚未建立批次，无需保存'
        key = identity.task_key(task) if task else None
        pending = recovery.pending(self.current_batch_dir)
        if key:
            mine = [p for p in pending if p.get('task_key') == key]
        else:
            mine = pending
        if mine:
            parts = []
            for item in mine:
                task_label = item.get('task_key') or '当前题'
                parts.append('%s·%s' % (task_label, item.get('kind') or '稿件'))
            kinds = '、'.join(sorted({p.get('kind') or '稿件' for p in mine}))
            label = (task.get('display_id') or task.get('sample_id')) if task else '本批次'
            raise ValueError('%s 还有 %d 处未落盘的%s内容（%s），已阻止本次操作；'
                             '请点上方的「恢复」或「忽略」处理后重试。'
                             % (label, len(mine), kinds, '、'.join(parts[:4])))
        return '保存屏障通过：没有未落盘内容'

    def _recovery_pending(self):
        """本批次尚未清理的恢复检查点摘要，供界面提示「有未落盘内容可恢复」。"""
        try:
            from . import recovery
            return recovery.pending(self.current_batch_dir)
        except (ValueError, OSError):
            return []

    def _recovery_checkpoint(self, task, kind, payload):
        from . import recovery
        if not self.current_batch_dir:
            raise ValueError('先建立批次，再记录恢复检查点')
        if kind not in recovery.KINDS:
            raise ValueError('未知恢复类型')
        if not isinstance(payload, dict):
            raise ValueError('恢复内容格式无效')
        recovery.record(self.current_batch_dir, kind, identity.task_key(task), payload,
                        batch_path=self.current_batch_dir)
        return '恢复检查点已记录（%s）' % kind

    def _recovery_clear(self, task, kind):
        from . import recovery
        if not self.current_batch_dir:
            return '尚未建立批次'
        recovery.clear(self.current_batch_dir, kind, identity.task_key(task))
        return '恢复检查点已清理（%s）' % kind

    def _current_restore_value(self, kind, key):
        """恢复前要备份的「当前磁盘内容」，按稿件类型取。"""
        try:
            if kind == 'quality':
                from . import r2v_quality
                return r2v_quality.load(self.current_batch_dir).get(key) or {}
            if kind == 'sections':
                self._load_review_sections()
                return self._review_sections.get(key) or {}
            if kind == 'draft':
                self._load_review_drafts()
                return {'text': self._review_drafts.get(key) or ''}
            if kind == 'markers':
                self._load_markers()
                return {'markers': self._review_markers.get(key) or []}
        except (OSError, ValueError):
            return {}
        return {}

    def _recovery_restore(self, task, kind):
        """把最新检查点交回前端，由前端填入编辑器并走正常保存。

        交出之前先把当前磁盘内容另存到 recovery/history/，恢复后仍可回溯，
        不会出现「点了恢复就再也拿不回原来那版」的情况。
        """
        from . import recovery
        if not self.current_batch_dir:
            raise ValueError('尚未建立批次')
        key = identity.task_key(task)
        data = recovery.read(self.current_batch_dir, kind, key)
        if not data or not isinstance(data.get('payload'), dict):
            raise ValueError('没有可恢复的检查点')
        spare = None
        try:
            spare = recovery.snapshot(self.current_batch_dir, kind, key,
                                      self._current_restore_value(kind, key))
        except (OSError, ValueError):
            spare = None
        return json.dumps({'kind': kind, 'saved_at': data.get('saved_at'),
                           'backup': spare.name if spare else '',
                           'payload': data['payload']}, ensure_ascii=False)

    def _load_durations(self):
        path=os.path.join(self.current_batch_dir,'_r2v_media_durations.json') if self.current_batch_dir else None
        if path!=getattr(self,'_duration_root',None):
            self._duration_root=path;self._durations={}
            if path and os.path.isfile(path):
                try:
                    with open(path,encoding='utf-8') as f:data=json.load(f)
                    if isinstance(data,dict):self._durations=data
                except (OSError,ValueError):pass
        return getattr(self,'_durations',{})

    def _record_action(self,action,ok,message):
        """真实动作留痕：诊诊断导出要能回答「哪个动作、返回什么、报了什么」。

        只记动作与结果文本，不记粘贴正文和链接，避免把任务内容带进诊断文件。
        """
        log=getattr(self,'_action_log',None)
        if log is None:log=self._action_log=[]
        entry={'at':time.strftime('%Y-%m-%d %H:%M:%S'),'action':action,'ok':bool(ok),
               'message':str(message or '')[:600]}
        log.append(entry)
        del log[:-20]
        if action in ('start','stop','ingest'):
            self._last_action=entry
        if action=='start':
            self._start_response=entry

    def _worker_state(self):
        """下载 worker 的真实可观测状态（线程对象、是否存活、最后错误、下载器）。"""
        worker=getattr(self,'worker',None)
        return {
            'created':worker is not None,
            'thread_name':getattr(worker,'name','') if worker is not None else '',
            'alive':bool(worker is not None and worker.is_alive()),
            'done':bool(getattr(self,'worker_done',True)),
            'downloader':getattr(self,'downloader',None) is not None,
            'stop_requested':bool(getattr(self,'_review_stop_requested',False)),
            'last_error':getattr(self,'_review_download_error','') or '',
        }

    def _t2v_columns(self,text):
        """无表头 T2V：返回真实列内容与字段清单，供用户逐列确认。

        只做「看得见的证据 + 待确认」，不返回任何自动猜出的 v1/v2 映射：
        列数、列位、长文篇数都不能作为字段身份依据（复核 T2V-01D）。
        只读：不改 self.tasks、不落盘、不启 worker。
        """
        from . import t2v_semantic
        from . import project_templates as templates
        from .parser import split_paste_rows
        rows=split_paste_rows(text or '')
        analysis=t2v_semantic.analyze(rows)
        columns=templates.preview(rows)
        for item in columns:
            # 只给内容事实，不给「猜它是哪一列」的结论。
            item.pop('role_hint',None)
        # 字段清单由 t2v_semantic 生成，前端不再自带一份顺序与 key。
        fields=t2v_semantic.field_definitions()
        return json.dumps({'kind':analysis['kind'],'reason':analysis.get('reason',''),
                           'mapping':analysis.get('columns') or {},
                           'mode':analysis.get('mode') or '',
                           'columns':columns,'fields':fields,
                           'rows':len(rows)},ensure_ascii=False)

    def _proofread_action(self,action,data,server,cid):
        """4.9.0 智能校对：只读诊断，不改稿件、不发布状态、不写存档。
        所有计算在本地完成，不接外部模型、不上传作业。"""
        from . import proofread,proof_base
        try:
            if action in ('proofread_check','proofread_preflight'):
                payload={key:data.get(key) for key in
                         ('task_id','project','template','role','fields','assets',
                          'duration','limits','rules','options','settings','scope','docs',
                          'disabled_builtin','machine_text')}
                if isinstance(payload.get('fields'),dict):
                    payload['fields']=proof_base.field_texts(payload['fields'])
                cur_task=next((t for t in getattr(self,'tasks',[]) if identity.task_key(t)==data.get('task')),None)
                if cur_task and not payload.get('machine_text'):
                    payload['machine_text']=cur_task.get('machine_annotation') or ''
                result=proofread.diagnose(payload)
                if action=='proofread_preflight':
                    result=proofread.preflight(result,data.get('field'),
                                               data.get('project') or 't2v')
                message=json.dumps(result,ensure_ascii=False)
            elif action=='proofread_renumber':
                fields=proof_base.field_texts(data.get('fields'))
                result=proofread.renumber_preview(fields,data.get('type'),
                                                  int(data.get('old') or 0),
                                                  int(data.get('new') or 0))
                message=json.dumps(result,ensure_ascii=False)
            elif action=='proofread_format_preview':
                fields=proof_base.field_texts(data.get('fields'))
                result=proofread.format_preview(fields,data.get('findings') or [],
                                                data.get('limits'))
                message=json.dumps(result,ensure_ascii=False)
            elif action=='proofread_rules':
                from . import rule_library
                custom=rule_library.list_rules(data.get('project'))
                disabled=rule_library.disabled_builtin()
                message=json.dumps({'builtin':proofread.builtin_rule_catalog(disabled),
                                    'custom':custom,
                                    'disabled_builtin':disabled},ensure_ascii=False)
            elif action=='rule_builtin_toggle':
                from . import rule_library
                saved=rule_library.set_builtin_enabled(data.get('rule_id'),
                                                       bool(data.get('enabled')))
                message=json.dumps(saved,ensure_ascii=False)
            elif action=='rule_defaults':
                from . import rule_library
                message=json.dumps(rule_library.restore_defaults(),ensure_ascii=False)
            else:
                raise ValueError('未知校对操作')
            self._record_action(action,True,'')
            server.finish(cid,True,message)
        except Exception as exc:
            self._record_action(action,False,str(exc))
            server.finish(cid,False,str(exc))

    def _review_action(self,event):
        server=getattr(self,'_review_server',None)
        if not server:return
        data=event['data'];action=data['action'];cid=event['id']
        task=next((t for t in self.tasks if identity.task_key(t)==data.get('task')),None)
        result_message='完成'
        try:
            if action in ('proofread_check','proofread_preflight','proofread_renumber','proofread_format_preview','proofread_rules','rule_builtin_toggle'):
                self._proofread_action(action,data,server,cid)
                return
            if action in ('start','stop','ingest','choose_dir','open_batch','refresh','import_task','exit_app','settings','task_reorder','write_tv2_archive','template_list','template_save','template_delete','template_rename','template_export','template_import','column_preview','ingest_template','recovery_pending','flush_saves','r2v_preview','r2v_refill','r2v_pack_export','r2v_pack_import','r2v_ingest','r2v_pick','t2v_columns','t2v_preview','rule_list','rule_save','rule_delete','rule_toggle','rule_toggle_batch','rule_export','rule_import','rule_defaults','save_redgreen_png','open_redgreen_folder','whisper_status','whisper_install_zip'):pass
            elif action=='copy_text' and data.get('field')!='original':pass
            elif task is None:raise ValueError('原任务已不存在，请重新选择')
            if action=='swap_video_assets':
                from .media_assignment import swap
                result_message=swap(self,task,data.get('reference'))
            elif action in ('task_archive','task_trash','task_restore','task_purge','task_reorder','library_folder'):
                from .task_library import perform
                result_message=perform(self,action,task,data)
            elif action in ('open_asset_link','import_local_asset','replace_local_asset'):
                asset=next((a for a in task['assets'] if '%s#%s'%(a['role'],a['index'])==data.get('asset')),None)
                if not asset:raise ValueError('素材已变化，请刷新后重试')
                if action=='open_asset_link':
                    from urllib.parse import urlsplit
                    if urlsplit(asset['url']).scheme not in ('http','https'):raise ValueError('链接格式无效')
                    if not webbrowser.open(asset['url'],new=2):raise ValueError('浏览器未打开，可右键复制原链接')
                    result_message='已在浏览器打开；请使用有权限的飞书账号下载后导入本地文件。'
                else:
                    path=data.get('path')
                    if not isinstance(path,str) or not path:raise ValueError('请先选择本地文件')
                    from .local_media import start
                    start(self,task,asset,path,cid,replace=action=='replace_local_asset');return
            elif action in ('reference_manage','copy_reference_image'):
                from .reference_management import action as reference_action
                result_message=reference_action(self,task,data)
            elif action=='select':
                key=identity.task_key(task)
                self.tree.selection_set(key);self.tree.see(key)
                self._on_tree_select()
                from . import ai_handoff
                ai_handoff.refresh_task_handoff_async(task, getattr(self, 'current_batch_dir', None), getattr(self, 'state', None))
            elif action=='video_analysis_fine_3fps':
                from . import ai_handoff, video_analysis
                batch_dir=getattr(self, 'current_batch_dir', None)
                st=getattr(self, 'state', None)
                def _after_fine(res):
                    if isinstance(res, dict) and res.get('status')=='ready':
                        ai_handoff.write_ai_handoff(task, batch_dir, st)
                started=video_analysis.refresh_video_analysis_async(
                    task, batch_dir, state=st, include_fine_3fps=True, on_done=_after_fine,
                )
                result_message='已在后台生成 3fps 细查帧（视频分析/全片细查_3fps/）' if started else '3fps 细查帧正在生成或当前题无本地目录'
            elif action=='save_redgreen_png':
                import base64, re as _re
                folder=str(data.get('folder') or '').strip()
                if not folder and task is not None:
                    from . import ai_handoff
                    td=ai_handoff._resolve_task_dir(task, getattr(self, 'current_batch_dir', None), getattr(self, 'state', None))
                    folder=str(td) if td else ''
                if not folder or not os.path.isdir(folder):
                    raise ValueError('请先选择有效的保存文件夹')
                raw_name=str(data.get('filename') or '红绿图.png')
                safe_name=_re.sub(r'[\\/:*?"<>|\r\n]+', '_', raw_name).strip() or '红绿图.png'
                if not safe_name.lower().endswith('.png'): safe_name+='.png'
                img_data=str(data.get('image') or '')
                if ',' in img_data: img_data=img_data.split(',', 1)[1]
                raw_bytes=base64.b64decode(img_data)
                if not raw_bytes.startswith(b'\x89PNG'):
                    raise ValueError('图片数据格式异常')
                out_path=os.path.join(folder, safe_name)
                tmp_path=out_path+'.tmp'
                with open(tmp_path, 'wb') as fh: fh.write(raw_bytes)
                os.replace(tmp_path, out_path)
                result_message=json.dumps({'path': out_path, 'folder': folder, 'filename': safe_name}, ensure_ascii=False)
            elif action=='open_redgreen_folder':
                folder=str(data.get('folder') or '').strip()
                if not folder or not os.path.isdir(folder):
                    raise ValueError('文件夹不存在')
                if sys.platform=='darwin': subprocess.Popen(['open', folder])
                elif os.name=='nt': os.startfile(folder)
                else: subprocess.Popen(['xdg-open', folder])
                result_message='已打开保存文件夹'
            elif action=='whisper_status':
                from . import whisper_addon
                result_message=json.dumps(whisper_addon.find_whisper(), ensure_ascii=False)
            elif action=='whisper_install_zip':
                from . import whisper_addon
                zpath=str(data.get('path') or '').strip()
                info=whisper_addon.install_addon_zip(zpath)
                result_message=json.dumps(info, ensure_ascii=False)
            elif action=='whisper_transcribe':
                from . import whisper_addon
                res=whisper_addon.transcribe_task_async(
                    task, getattr(self, 'current_batch_dir', None), getattr(self, 'state', None),
                )
                result_message=json.dumps(res, ensure_ascii=False)
            elif action=='copy_files':
                ids=data.get('assets',[])
                if not isinstance(ids,list) or not ids:raise ValueError('请先选择素材')
                known={'%s#%s'%(a['role'],a['index']):a for a in task['assets']}
                if len(ids)!=len(set(ids)) or any(a not in known for a in ids):raise ValueError('素材选择已变化，请重新选择')
                if not self._copy_asset_files(task,[known[a] for a in ids]):raise ValueError('素材复制未完成；请检查缺失文件或系统剪贴板')
            elif action=='copy_text':
                text=task.get('original_instruction','') if data.get('field')=='original' else data.get('text','')
                if not isinstance(text,str):raise ValueError('原文格式无效')
                self._copy_text(text)
            elif action=='quality_versions':
                from . import r2v_quality
                result_message=json.dumps(
                    r2v_quality.versions(self.current_batch_dir, identity.task_key(task)),
                    ensure_ascii=False)
            elif action in ('save_quality_document','copy_quality_document'):
                from . import r2v_quality
                document=r2v_quality.validate(data.get('document'))
                if task.get('project')=='t2v':
                    # T2V 没有「整页质检稿」，只有独立质检意见字段：
                    # 必须真正落到任务里，否则切稿后意见丢失（复核 DOC-01）。
                    if action=='copy_quality_document':
                        self._copy_text(document.get('opinion',''))
                        result_message='质检意见已复制'
                    else:
                        store_t2v_opinion(task,document.get('opinion',''))
                        from .task_library import persist
                        persist(self)
                        result_message='质检意见已保存'
                elif action=='save_quality_document':
                    initial = data.get('initial')
                    if initial is not None:
                        initial = r2v_quality.validate(initial)
                    r2v_quality.save(self.current_batch_dir, identity.task_key(task), document,
                                     initial=initial, restore=data.get('restore') is True,
                                     expected=data.get('expected', ...))
                    from . import recovery, ai_handoff
                    recovery.clear(self.current_batch_dir,'quality',identity.task_key(task))
                    ai_handoff.refresh_task_handoff_async(task, self.current_batch_dir, getattr(self, 'state', None), quality_doc=document)
                    result_message='整页质检稿与颜色已保存'
                else:
                    from .rich_clipboard import copy_rich_table
                    if data.get('field')=='opinion':
                        self._copy_text(document.get('opinion',''))
                    else:
                        text,html=r2v_quality.clipboard(document,data.get('target'))
                        copy_rich_table(text,html)
                    result_message='质检意见已复制' if data.get('field')=='opinion' else '已复制整篇质检稿（含局部字色），请直接粘贴到目标单元格'
            elif action=='save_draft':
                text=data.get('text','')
                if not isinstance(text,str) or len(text)>1_000_000:raise ValueError('核对稿过长或格式错误')
                if not self.current_batch_dir:raise ValueError('先开始收取，建立本题保存目录')
                self._load_review_drafts()
                self._review_drafts[identity.task_key(task)]=text
                path=self._draft_path();tmp=path+'.tmp'
                with open(tmp,'w',encoding='utf-8') as f:json.dump(self._review_drafts,f,ensure_ascii=False,indent=1)
                os.replace(tmp,path)
                from . import recovery
                recovery.clear(self.current_batch_dir,'draft',identity.task_key(task))
            elif action=='sections_versions':
                from . import recovery
                key=section_storage_key(identity.task_key(task),data.get('alternate') is True)
                result_message=json.dumps(recovery.versions(self.current_batch_dir,'sections',key),ensure_ascii=False)
            elif action=='save_sections':
                self._save_review_sections(task,data.get('sections'),data.get('runs'),data.get('alternate') is True,
                                           restore=data.get('restore') is True)
                from . import recovery
                recovery.clear(self.current_batch_dir,'sections',
                               section_storage_key(identity.task_key(task),data.get('alternate') is True))
                result_message='六章核对稿与文字颜色已保存'
            elif action=='set_tv2_machine':
                self._set_tv2_machine(task, data.get('text'))
                result_message='机标原文已补录'
            elif action=='copy_sections_tsv':
                from . import export
                cleaned=self._validate_review_sections(task,data.get('sections'))
                tsv=export.build_tv2_row_tsv(cleaned)
                self._copy_text(tsv)
                try:
                    archive_path,count=self._write_tv2_archive()
                    result_message='已复制六列核对稿，已更新本批存档（%d 题）。' % count
                except OSError:
                    result_message='已复制六列核对稿。批次存档写入失败，可稍后点「写本批存档」。'
            elif action=='copy_sections_rich':
                from . import export
                from .rich_clipboard import copy_rich_table
                from .rich_text import (build_document_clipboard,
                                        build_sheet_clipboard,
                                        build_tv2_document_clipboard,
                                        build_tv2_rich_html)
                cleaned=self._validate_review_sections(task,data.get('sections'))
                runs=data.get('runs')
                field=data.get('field')
                target=data.get('target')
                if target not in ('doc','sheet'):
                    target='doc' if field is not None else 'sheet'
                if field is not None:
                    if target=='sheet':
                        # 飞书表格：<table> + data-sheet-value 单元格富文本 JSON，
                        # 每个 run 三重写色；片段形态在表格里会被当纯文本。
                        text,html=build_sheet_clipboard(cleaned,runs,field)
                        # 实测：选中单元格直接 ⌘V 生效，双击进编辑态反而丢格式。
                        tip='在飞书表格单击选中目标单元格后直接按 ⌘V（无需双击进编辑态）'
                    else:
                        # 飞书文档：扁平 HTML 片段，不能用 <table> 包裹。
                        text,html=build_document_clipboard(cleaned,runs,field)
                        tip='在飞书文档直接按 ⌘V'
                    copy_rich_table(text,html)
                    server.finish(cid,True,'已复制「%s」（%s，10 号字）。%s，局部字色与飞书色板一致。'
                                 % (field,'表格' if target=='sheet' else '文档',tip))
                    return
                if target=='doc':
                    text,html=build_tv2_document_clipboard(cleaned,runs)
                    copy_rich_table(text,html)
                    paste_tip='在飞书文档直接按 ⌘V（保留六栏全部局部字色）。'
                else:
                    copy_rich_table(export.build_tv2_row_tsv(cleaned),
                                    build_tv2_rich_html(cleaned,runs))
                    paste_tip='在飞书表格选中起始单元格后按 ⌘V。'
                try:
                    archive_path,count=self._write_tv2_archive()
                    result_message='已复制带颜色六列并更新本批存档（%d 题）。%s' % (count,paste_tip)
                except OSError:
                    result_message='已复制带颜色六列。%s批次存档可稍后单独写入。' % paste_tip
            elif action=='write_tv2_archive':
                archive_path,count=self._write_tv2_archive()
                result_message='已写入本批六列存档：%s（%d 题）' % (
                    os.path.basename(archive_path),count)
            elif action=='copy_review_material':
                # §6.4 复制复核材料：汇总当前题素材 URL、机标/人标稿与必要上下文，
                # 供标注/质检交给第三方 Agent 复核。仅用户主动点击时复制，不上传。
                from . import export
                work=task.get('t2v_work_mode') or (
                    'quality' if (task.get('mark_c_sections') or {}) else 'annotate')
                # 质检默认带人标 + 当前质检稿；标注默认带机标 + 当前标注稿。
                lines=['【任务】%s · %s' % (
                    task.get('sample_id') or task.get('row') or '', task.get('name') or '')]
                assets=task.get('assets') or []
                if assets:
                    lines.append('')
                    lines.append('【素材链接】')
                    for asset in assets:
                        role=asset.get('role') or ''
                        label={'target_video':'目标视频','reference_image':'参考图片',
                               'reference_audio':'参考音频','reference_video':'参考视频'}.get(role, role)
                        lines.append('- %s：%s' % (label, asset.get('url') or ''))
                lines.append('')
                if work=='quality':
                    source=task.get('mark_c_sections') or {}
                    lines.append('【人标原稿（6 栏）】')
                    for name in ('基调','场景','主体','画面元素','总结','自然指令'):
                        lines.append('%s：%s' % (name, source.get(name) or ''))
                else:
                    lines.append('【机标稿】')
                    lines.append(task.get('machine_annotation') or '（无机标）')
                current=task.get('sections') or {}
                if any((current.get(n) or '').strip()
                       for n in ('基调','场景','主体','画面元素','总结','自然指令')):
                    lines.append('')
                    lines.append('【当前工作稿（%s）】' % ('质检稿' if work=='quality' else '标注稿'))
                    for name in ('基调','场景','主体','画面元素','总结','自然指令'):
                        lines.append('%s：%s' % (name, current.get(name) or ''))
                opinion=task.get('t2v_quality_opinion') or ''
                if opinion.strip():
                    lines.append('')
                    lines.append('【质检意见】')
                    lines.append(opinion)
                lines.append('')
                lines.append('【提示】以上内容用于交给第三方 Agent / 质检 skill 复核，'
                             '请对照素材与原稿逐条核查后给出结论。')
                material='\n'.join(lines)
                self._copy_text(material)
                result_message='已复制复核材料（%s、素材 %d 条）。' % (
                    '人标原稿' if work=='quality' else '机标稿', len(assets))
            elif action=='generate_sections':
                from . import llm_client, markc, t2v_draft, t2v_prompt
                if task.get('project')!='t2v':raise ValueError('AI 出稿只适用于 T2V 题目')
                if markc.has_content(task.get('mark_c_sections')):
                    raise ValueError('本行带有标C，按约定不启用 AI 出稿；请用「机标」「标C」页栏人工核对')
                if not self.current_batch_dir:raise ValueError('先开始收取，建立本题保存目录')
                if not llm_client.configured():
                    raise ValueError('未配置 LLM：请设置 R2V_LLM_BASE_URL / R2V_LLM_API_KEY / R2V_LLM_MODEL，或填写 llm-config.json')
                cfg=llm_client.load_config()
                machine=task.get('machine_annotation') or ''
                meta=task.get('tv2_meta') or {}
                tid=identity.task_key(task)
                root=self.current_batch_dir
                def work():
                    try:
                        raw=llm_client.chat(t2v_prompt.SYSTEM_PROMPT,
                                            t2v_prompt.build_user(machine,meta),cfg)
                        sections=t2v_prompt.parse_sections(raw)
                        record=t2v_draft.make_record(sections,cfg['model'],
                            hashlib.sha256(machine.encode('utf-8')).hexdigest(),
                            t2v_prompt.PROMPT_VERSION)
                        t2v_draft.save(root,tid,record)
                        server.finish_data(cid,{'sections':sections,
                            'stats':t2v_draft.stats(root,tid)})
                    except Exception as exc:
                        server.finish(cid,False,str(exc))
                import threading
                threading.Thread(target=work,daemon=True,name='r2v-t2v-ai').start()
                return
            elif action=='adopt_sections':
                from . import t2v_draft
                names=data.get('names')
                if not isinstance(names,list) or not names or not all(isinstance(n,str) for n in names):
                    raise ValueError('请先选择要采纳的栏位')
                tid=identity.task_key(task)
                record=t2v_draft.mark_adopted(self.current_batch_dir,tid,names)
                draft=record.get('sections') or {}
                self._load_review_sections()
                merged=dict(self._review_sections.get(tid) or {})
                for name in names:merged[name]=draft.get(name,'')
                self._save_review_sections(task,merged)
                result_message='已采纳 %d 栏到核对稿' % len(names)
            elif action=='draft_stats':
                from . import t2v_draft
                tid=identity.task_key(task)
                self._load_review_sections()
                result_message=json.dumps(t2v_draft.stats(
                    self.current_batch_dir,tid,
                    self._review_sections.get(tid)),ensure_ascii=False)
            elif action=='recovery_checkpoint':
                result_message=self._recovery_checkpoint(task,data.get('kind'),data.get('payload'))
            elif action=='recovery_clear':
                result_message=self._recovery_clear(task,data.get('kind'))
            elif action=='recovery_restore':
                result_message=self._recovery_restore(task,data.get('kind'))
            elif action=='recovery_pending':
                # 屏障被挡时前端拿这份数据直接渲染「恢复/忽略」按钮，
                # 不再出现「后端说没保存、界面却找不到处理入口」的死胡同。
                result_message=json.dumps(self._recovery_pending(),ensure_ascii=False)
            elif action=='flush_saves':
                # P1-C 保存屏障：前端在切题/归档/导出/退出前先调用，确认无未落盘内容。
                result_message=self._flush_pending_saves(task)
            elif action=='template_list':
                from . import project_templates as templates
                result_message=json.dumps(templates.list_templates(),ensure_ascii=False)
            elif action=='template_save':
                from . import project_templates as templates
                from .parser import split_paste_rows
                rows=split_paste_rows(data.get('text') or '')
                record=templates.save_template(data.get('name'),data.get('project'),
                                               data.get('mapping'),rows,
                                               template_id=data.get('template_id'))
                result_message=json.dumps(record,ensure_ascii=False)
            elif action=='template_rename':
                from . import project_templates as templates
                templates.rename(data.get('template_id'), data.get('name'))
                result_message='格式已改名'
            elif action=='template_delete':
                from . import project_templates as templates
                templates.delete(data.get('template_id'))
                result_message='模板已删除'
            elif action=='template_export':
                from . import project_templates as templates
                result_message=templates.export_template(data.get('template_id'))
            elif action=='template_import':
                from . import project_templates as templates
                record=templates.import_template(data.get('payload'))
                result_message=json.dumps(record,ensure_ascii=False)
            elif action=='rule_list':
                from . import rule_library
                result_message=json.dumps(rule_library.list_rules(
                    data.get('project')),ensure_ascii=False)
            elif action=='rule_save':
                from . import rule_library
                rule=rule_library.save_rule(data.get('rule'),data.get('rule_id'))
                result_message=json.dumps(rule,ensure_ascii=False)
            elif action=='rule_delete':
                from . import rule_library
                rule_library.delete_rule(data.get('rule_id'))
                result_message='规则已删除'
            elif action=='rule_toggle':
                from . import rule_library
                rule=rule_library.set_enabled(data.get('rule_id'),
                                              bool(data.get('enabled')))
                result_message='规则已'+('启用' if rule.get('enabled') else '停用')
            elif action=='rule_toggle_batch':
                from . import rule_library
                hit=rule_library.toggle_batch(data.get('rule_ids'),
                                              bool(data.get('enabled')))
                result_message='已批量%s %d 条规则' % (
                    '启用' if data.get('enabled') else '停用', hit)
            elif action=='rule_export':
                from . import rule_library
                result_message=json.dumps(rule_library.export_rules(),
                                          ensure_ascii=False)
            elif action=='rule_import':
                from . import rule_library
                record=rule_library.import_rules(data.get('payload'),
                                                 bool(data.get('replace')))
                result_message=json.dumps(record,ensure_ascii=False)
            elif action=='column_preview':
                from . import project_templates as templates
                from .parser import split_paste_rows
                rows=split_paste_rows(data.get('text') or '')
                match,reason=templates.match(rows,data.get('project'))
                result_message=json.dumps({'columns':templates.preview(rows),
                                           'match':match,'reason':reason},ensure_ascii=False)
            elif action=='t2v_remap':
                # §4.3 就地修正：dry_run 只出对照，不动任务；apply 才落库。
                # 落点是「用户看得见、会复制出去的六栏工作稿」，不是后台字段：
                # 只改 t2v_v2_fields 会出现「后台换了列、稿子还是原文」的假修正。
                from . import t2v_remap
                from .rich_text import plain_runs
                import copy
                columns=data.get('columns') or {}
                if not isinstance(columns,dict):raise ValueError('列映射格式无效')
                # 槽位必须与页面当前可见的那份稿子一致：预览与落地都锁在同一槽，
                # 否则会出现「改的是主槽、用户看的是备用槽」。
                mode=data.get('doc_mode') or ''
                alternate=data.get('alternate') is True
                if self._slot_is_alternate(task,mode)!=alternate:
                    raise ValueError('当前工作稿槽位已变化，请重新打开修正')
                blocks=data.get('blocks')
                only_empty=bool(data.get('only_empty'))
                overwrite=bool(data.get('overwrite_manual'))
                tid=identity.task_key(task)
                slot=section_storage_key(tid,alternate)
                slot_info={'alternate':alternate,'mode':mode,
                           'name':('备用槽' if alternate else '主槽')+'·'+
                                  {'markc':'质检稿','sections':'标注稿',
                                   'machine':'机标稿','quality':'质检稿'}.get(mode,'工作稿')}
                sections,saved=self._work_sections_for(task,alternate,mode)
                self._load_review_section_runs()
                current_runs=self._review_section_runs.get(slot) or plain_runs(sections)
                if data.get('dry_run'):
                    plan=t2v_remap.plan(task,columns,blocks,only_empty,overwrite,sections)
                    plan['sections_saved']=saved
                    plan['slot']=slot_info
                else:
                    previous=copy.deepcopy(task)
                    prev_sections=self._review_sections.get(slot)
                    prev_runs=self._review_section_runs.get(slot)
                    index=next(i for i,t in enumerate(self.tasks) if t is task)
                    plan,wrote=t2v_remap.apply(previous,columns,blocks,only_empty,overwrite,sections)
                    next_sections=plan.pop('sections',None)
                    written=[c for c in plan['changes'] if c['write']]
                    recolour={t2v_remap.SECTION_NAMES[c['field']] for c in written
                              if c['field'] in t2v_remap.SECTION_NAMES}
                    if not written:next_sections=None
                    try:
                        if next_sections is not None:
                            next_runs=self._merge_section_runs(previous,alternate,sections,
                                                              current_runs,next_sections,recolour)
                            self._save_review_sections(previous,next_sections,next_runs,alternate)
                            plan['sections_saved']=True
                        if plan.get('target_changed'):
                            self._reset_target_assets(previous)
                        self.tasks[index]=previous
                        if wrote or plan.get('mapping_changed'):
                            from .task_library import persist
                            persist(self)
                    except Exception:
                        # 全成或全不成：任务、正文、颜色、历史一起回滚，
                        # 不能只把任务改了一半再报「原结果已保留」。
                        self.tasks[index]=task
                        if next_sections is not None:
                            try:
                                self._restore_slot(task,alternate,prev_sections,prev_runs)
                            except Exception:
                                pass
                        raise
                    plan['wrote']=wrote
                    plan['slot']=slot_info
                    if wrote:
                        message='已按新映射修正 %d 个字段（%s）' % (len(written),slot_info['name'])
                    elif plan.get('mapping_changed'):
                        message='列映射已更新，没有内容需要改写（%s）' % slot_info['name']
                    else:
                        message='没有字段需要写入，原结果保留（%s）' % slot_info['name']
                    self._record_action('t2v_remap',True,message)
                result_message=json.dumps(plan,ensure_ascii=False)
            elif action=='provenance_detail':
                # 完整原值按需取：快照只带摘要，避免每 100ms 把整篇正文推给前端。
                result_message=json.dumps(task.get('provenance') or {},ensure_ascii=False)
            elif action in ('t2v_columns','t2v_preview'):
                # 无表头 T2V 逐列确认：只回列事实与字段清单，不猜字段身份。
                # t2v_preview 是同义动作名（改造方案里的叫法），共用同一实现。
                result_message=self._t2v_columns(data.get('text') or '')
            elif action=='ingest_template':
                from . import project_templates as templates
                from . import parser
                from .parser import parse_with_template
                template=templates.get(data.get('template_id'))
                if not template:raise ValueError('模板不存在，请重新选择项目格式')
                queued=data.get('template_snapshot')
                if isinstance(queued,dict) and queued.get('id')==template['id']:template=queued
                rows=parser.split_paste_rows(data.get('text') or '')
                # 选中模板不等于结构仍一致：列重排/增删列时必须回到字段确认，
                # 不能沿用旧映射把内容写错列。
                templates.assert_compatible(template,rows)
                layout=templates.layout_from_mapping(template['mapping'],template['project'])
                parsed,notes=parse_with_template(data.get('text') or '',layout,
                                                 source_name=template.get('name') or '项目模板')
                for item in parsed:item['project_id']=template['id']
                row_text=data.get('rows')
                if isinstance(row_text,str) and row_text.strip():
                    # 模板只解决「列怎么对应」，题号仍按原表填写；数量不符整批不导入。
                    identity.bind_row_numbers(parsed,row_text)
                before=len(self.tasks)
                self.tasks,actions=parser.merge_into(self.tasks,parsed,'normal')
                if self.state is not None:
                    for t in self.tasks:self.state.register_task(t)
                self._apply_batch_rows(auto=True)
                from .task_library import persist
                persist(self)
                self._rebuild_list()
                added=sum(1 for a in actions if a['action']=='added')
                restored=sum(1 for a in actions if a['action']=='restored')
                reused=sum(1 for a in actions if a['action'] in ('reused','duplicate'))
                affected=[a['task_key'] for a in actions if a['action'] in ('added','restored','reused')]
                # 参考素材允许某类整批为空（只有图片 / 只有视频都正常），
                # 这里只如实报出本批素材组合，不当成异常，也不要求换项目。
                mix={'reference_image':0,'reference_audio':0,'reference_video':0}
                for item in parsed:
                    for asset in (item.get('assets') or []):
                        role=asset.get('role')
                        if role in mix:mix[role]+=1
                mix_text='本批素材：图 %d / 视 %d / 音 %d'%(
                    mix['reference_image'],mix['reference_video'],mix['reference_audio'])
                if not any(mix.values()):
                    mix_text+='（本批没有参考素材，只用目标视频，属正常组合）'
                self._review_ingest_result={'added':added,'restored':restored,'reused':reused,
                                            'visible':sum(t.get('task_status','active')=='active' for t in self.tasks),
                                            'task_ids':affected,
                                            'row_count':len(parsed),
                                            'asset_mix':mix,
                                            'message':'按模板「%s」导入 %d 题%s%s；%s。'%(
                                                template.get('name'),added,
                                                ('，恢复 %d 题'%restored) if restored else '',
                                                ('，复用 %d 题'%reused) if reused else '',
                                                mix_text)}
                result_message=json.dumps(self._review_ingest_result,ensure_ascii=False)
            elif action=='save_markers':
                if not self.current_batch_dir:raise ValueError('请先建立下载批次，再保存时间点')
                markers=self._validate_markers(data.get('markers'))
                self._load_markers();self._review_markers[identity.task_key(task)]=markers
                tmp=self._marker_root+'.tmp'
                with open(tmp,'w',encoding='utf-8') as f:json.dump(self._review_markers,f,ensure_ascii=False,indent=1)
                os.replace(tmp,self._marker_root)
                from . import recovery
                recovery.clear(self.current_batch_dir,'markers',identity.task_key(task))
            elif action=='save_duration':
                a=next((a for a in task['assets'] if '%s#%s'%(a['role'],a['index'])==data.get('asset') and a['role']==ROLE_TARGET),None)
                if not a:raise ValueError('目标视频已变化')
                path=self._asset_full_path(task,a) if self.state else None
                if not path or not os.path.isfile(path):raise ValueError('目标视频尚未下载')
                info=os.stat(path);tid=identity.task_key(task)
                fid=hashlib.sha256((tid+'|'+data['asset']).encode()).hexdigest()[:32]
                from .media_assignment import version
                if data.get('fileId')!=fid or data.get('version')!=version(info,self.state.get_asset_record(task,a)) or data.get('size')!=info.st_size:raise ValueError('视频版本已变化，请重新读取时长')
                duration=data.get('duration')
                if isinstance(duration,bool) or not isinstance(duration,(float,int)) or not math.isfinite(duration) or not 0<duration<=86400:raise ValueError('时长无效')
                if not self.current_batch_dir:raise ValueError('尚未建立批次')
                values=self._load_durations();values[tid]={'duration':duration,'fileId':fid,'version':str(info.st_mtime_ns),'size':info.st_size}
                temp=self._duration_root+'.tmp'
                with open(temp,'w',encoding='utf-8') as f:json.dump(values,f,ensure_ascii=False)
                os.replace(temp,self._duration_root)
            elif action in ('skip_asset','skip_task','retry_task'):
                if action=='retry_task' and not self.state:
                    result_message=self._review_download_control('start')
                else:
                    if not self.state:raise ValueError('请先建立下载批次')
                    selected=[a for a in task['assets'] if action!='skip_asset' or '%s#%s'%(a['role'],a['index'])==data.get('asset')]
                    if not selected:raise ValueError('素材已变化')
                    if action=='retry_task':
                        if self._review_download_busy():raise ValueError('请先停止下载，再重试本题；其他操作可继续使用')
                        self.state.register_task(task)
                        for a in selected:self.state.update_asset_record(task,a,{'skip_download':False,'auto_skipped':False})
                        self.state.save()
                        from .state import pending_assets
                        if not pending_assets(self.state,task):
                            result_message='本题素材均已就绪，无需重试。'
                        else:
                            self._run_downloader(only_failed=True,tasks_override=[task])
                            result_message='只重试本题未完成素材，已下载内容保留。'
                    else:
                        skipped=0
                        for a in selected:
                            path=self._asset_full_path(task,a)
                            if path and os.path.isfile(path) and os.path.getsize(path)>0:continue
                            if self.downloader and self._review_download_busy():self.downloader.skip(identity.task_key(task),a)
                            self.state.update_asset_record(task,a,{'skip_download':True,'auto_skipped':False,'download_status':ST_FAILED,'error':'已跳过，可稍后单独重试'})
                            skipped+=1
                        self.state.save()
                        result_message='已跳过 %d 项，其他素材继续下载，可正常核对。'%skipped
            elif action in ('asset_text','retry_asset'):
                a=next((a for a in task['assets'] if '%s#%s'%(a['role'],a['index'])==data.get('asset')),None)
                if not a:raise ValueError('素材已变化')
                if action=='asset_text':
                    if data.get('field')=='path':
                        path=self._asset_full_path(task,a) if self.state else None
                        if not path or not os.path.isfile(path):raise ValueError('素材尚未下载')
                        self._copy_text(os.path.abspath(path))
                    else:self._copy_text(a.get('url',''))
                else:
                    if self._review_download_busy():raise ValueError('请先停止当前队列，再重下此项')
                    if not self.state:raise ValueError('先建立下载批次')
                    self.state.update_asset_record(task,a,{'sha256':None,'download_status':'pending','skip_download':False,'auto_skipped':False})
                    self.state.save()
                    clone=dict(task);clone['assets']=[a]
                    self._run_downloader(only_failed=False,tasks_override=[clone])
                    result_message='只重试此项，其他素材不受影响。'
            elif action=='save_view':
                from .media_assignment import target_info
                active=target_info(self,task)
                if active and data.get('view',{}).get('mediaKey')!=active[2]:
                    server.finish(cid,True,'已忽略旧视频的播放位置');return
                self._save_view(identity.task_key(task),data.get('view'))
            elif action in ('export_task','import_task'):
                self._transfer_task(action,task,cid)
                return
            elif action=='locate':
                from pathlib import Path
                import sys
                module=sys.modules[type(self).__module__]
                path=self._attachment_dir(task)
                if not Path(path).is_dir():raise ValueError('本题尚无下载文件夹，请先抓取')
                module.open_path(path)
            elif action in ('locate_asset','system_open'):
                a=next((a for a in task['assets'] if '%s#%s'%(a['role'],a['index'])==data.get('asset')),None)
                if not a:raise ValueError('素材已变化')
                path=self._asset_full_path(task,a) if self.state else None
                if not path or not os.path.isfile(path):raise ValueError('素材尚未下载或已被移走')
                import sys
                sys.modules[type(self).__module__].open_path(path,select=action=='locate_asset')
            elif action=='set_identity':
                from .row_identity import set_identity
                result_message=set_identity(self,task,data.get('row',''),data.get('display',''))
            elif action=='set_row':
                row=str(data.get('row','')).strip()
                if not row:raise ValueError('编号不能为空')
                from .row_identity import set_identity
                result_message=set_identity(self,task,row if row.isdecimal() else str(task.get('original_row') or ''),(task.get('display_id') or '') if row.isdecimal() else row)
            elif action=='r2v_ingest':
                # R2V 主抓取：逐行三块解析，直接入既有任务库；T2V 不受影响。
                from . import parser as intake_parser
                from .r2v_core import parse_tasks, preview_task
                from .r2v_ingest import build_tasks
                text=data.get('text','')
                if not isinstance(text,str) or not text.strip():raise ValueError('请先粘贴任务')
                if self._parse_running or self._parse_queue:raise ValueError('上一批仍在识别，请稍后再加入')
                # 项目路由护栏：T2V 不应被默认 R2V 入口吞掉（复核 P0-5）。
                head_line = text.splitlines()[0] if text.splitlines() else ''
                header_cells = [c.strip() for c in head_line.replace('\r', '').split('\t')]
                from . import t2v_semantic
                from .parser import _split_rows_tsv
                t2v_header = ('caption_v2' in header_cells or 'clip_url' in header_cells or
                              'boss链接' in header_cells or '最终-切片' in header_cells or '最终-video' in header_cells or
                              ('raw_id' in header_cells and '视频地址' in header_cells))
                try:
                    semantic_kind = t2v_semantic.analyze(_split_rows_tsv(text))['kind']
                except Exception:
                    semantic_kind = 'not_t2v'
                if t2v_header or semantic_kind in ('header', 'need_confirm'):
                    if semantic_kind == 'need_confirm':
                        raise ValueError('识别到疑似 T2V 表（无表头且字段身份无法可靠判断）。'
                                         '在确认列映射前不会生成任务，也不会进入 R2V；'
                                         '请切换到「T2V 项目」并确认列映射，或复制含表头的原表。')
                    raise ValueError('识别到 T2V 项目内容；请在输入区切换到「T2V 项目」，'
                                     '不要送入 R2V 三块抓取。')
                parsed=parse_tasks(text, source_name='R2V主抓取', rules=data.get('rules'))
                new_tasks=build_tasks(parsed)
                if not new_tasks:raise ValueError('没有识别到任务行，请检查粘贴内容')
                if str(data.get('rows') or '').strip():identity.bind_row_numbers(new_tasks,str(data['rows']))
                before=len(self.tasks)
                self.tasks,actions=intake_parser.merge_into(self.tasks,new_tasks,'normal')
                if self.state is not None:
                    for t in self.tasks:self.state.register_task(t)
                self._apply_batch_rows(auto=True)
                from .task_library import persist
                persist(self)
                self._rebuild_list()
                added=len(self.tasks)-before
                restored=sum(a['action']=='restored' for a in actions)
                reused=sum(a['action']=='duplicate' for a in actions)
                affected=[a['task_key'] for a in actions if a['action'] in ('added','restored','duplicate')]
                message='新增 %d 题、恢复 %d 题、复用 %d 题；列表共 %d 题。'%(added,restored,reused,len(self.tasks))
                for a in actions:
                    if a.get('message'):self._set_info([a['message']])
                self._set_status(message)
                self._review_ingest_result={'added':added,'restored':restored,'reused':reused,
                                            'visible':len(self.tasks),'task_ids':affected,
                                            'message':message}
                result_message=json.dumps({'message':message,'task_ids':affected,
                    'added':added,'restored':restored,'reused':reused,
                    'tasks':[preview_task(t) for t in parsed['tasks']]},ensure_ascii=False)
            elif action=='r2v_preview':
                # 只返回 draft_id + 精简预览；原始单元格与完整文稿留在服务端。
                from .r2v_core import parse_tasks, preview_task
                drafts=getattr(self,'_r2v_drafts',None)
                if drafts is None:drafts=self._r2v_drafts={}
                parsed=parse_tasks(data.get('text',''), source_name='三块预览',
                                   rules=data.get('rules'))
                previews=[]
                for item in parsed['tasks']:
                    did=hashlib.sha1(('%s%s%s'%(time.time(),item['task_id'],len(drafts))).encode()).hexdigest()[:12]
                    drafts[did]={'tasks':[item],'active_task_id':item['task_id']}
                    previews.append(preview_task(item))
                result_message=json.dumps({'draft_id':previews[0]['task_id'] if previews else '',
                                           'drafts':[p['task_id'] for p in previews],
                                           'previews':previews},ensure_ascii=False)
            elif action=='r2v_refill':
                # 块级回填：服务端草稿或原任务；前端只拿精简预览。
                from .r2v_core import parse_tasks, preview_task
                from .r2v_refill import apply_rules
                from .r2v_ingest import draft_of, sync_task
                task_id=data.get('task_id')
                uid=data.get('r2v_uid') or task_id
                draft_id=data.get('draft_id')
                if draft_id:
                    state=(getattr(self,'_r2v_drafts',{}) or {}).get(draft_id)
                    if state is None:raise ValueError('草稿已失效，请重新抓取')
                elif uid:
                    # 唯一定位：先按内容身份 r2v_uid，兼容旧版只有可读 task_id 的草稿。
                    task=next((t for t in self.tasks if t.get('r2v_uid')==uid),None)
                    if task is None:
                        # 仅当可读 ID 在本批次唯一时才兼容旧调用方，避免同名误伤。
                        legacy=[t for t in self.tasks if t.get('r2v_task_id')==uid]
                        if len(legacy)==1:task=legacy[0]
                    if task is None:raise ValueError('任务不在当前批次中')
                    state={'tasks':[draft_of(task)],
                           'active_task_id':task.get('r2v_uid') or task_id}
                    uid=task.get('r2v_uid') or uid
                else:
                    state=data.get('state')
                if not isinstance(state,dict):raise ValueError('缺少任务草稿状态')
                outcome=apply_rules(
                    state, data.get('text'),
                    blocks=data.get('blocks'),
                    only_empty=bool(data.get('only_empty')),
                    protected=data.get('protected'),
                    tokens=data.get('tokens'),
                    rules=data.get('rules'),
                    task_id=uid or state.get('active_task_id'),
                    source_name=data.get('source_name') or '块级回填')
                if uid and outcome.get('ok'):
                    updated=outcome['state'].get('tasks') or []
                    if updated:
                        task=next((t for t in self.tasks if t.get('r2v_uid')==uid),None)
                        if task is None:
                            legacy=[t for t in self.tasks if t.get('r2v_task_id')==uid]
                            if len(legacy)==1:task=legacy[0]
                        if task is not None:
                            sync_task(task,updated[0])
                            from .task_library import persist
                            persist(self)
                            self._publish_review(force=True)
                result_message=json.dumps({
                    'ok':outcome['ok'],'error':outcome.get('error',''),
                    'changed':outcome.get('changed',[]),
                    'preview':outcome.get('after') or outcome.get('preview'),
                    'draft_id':draft_id,'task_id':task_id,'r2v_uid':uid},ensure_ascii=False,default=str)
            elif action=='r2v_pack_export':
                from .r2v_template_pack import export_pack
                result_message=export_pack(data.get('pack'))
            elif action=='r2v_pack_import':
                from .r2v_template_pack import import_pack
                result_message=json.dumps(import_pack(data.get('payload')),ensure_ascii=False)
            elif action=='ingest':
                text=data.get('text','');rows=data.get('rows','')
                if not isinstance(text,str) or not text.strip():raise ValueError('请先粘贴任务')
                if self._parse_running or self._parse_queue:raise ValueError('上一批仍在识别，请稍后再加入')
                self.mode_var.set('回扫' if data.get('mode')=='rescan' else '普通')
                self.paste.delete('1.0','end');self.paste.insert('1.0',text)
                self.rows_entry.delete(0,'end');self.rows_entry.insert(0,str(rows))
                semantic_columns=data.get('semantic_columns')
                if semantic_columns is not None and not isinstance(semantic_columns,dict):
                    raise ValueError('列映射格式无效')
                self._ingest(auto=False,semantic_columns=semantic_columns)
                if not self._parse_running and not self._parse_queue:raise ValueError('未启动识别，请检查列布局设置')
                self._review_ingest_pending=(cid,self._active_parse_key,str(rows))
                return
            elif action in ('start','stop'):
                # Old clients still send action=start; its default is now safely
                # idempotent start, never a toggle based on a stale UI label.
                result_message=self._review_download_control('stop' if action=='stop' else data.get('intent','start'))
            elif action=='exit_app':
                if getattr(self,'_transfer_busy',False):raise ValueError('请等待本地文件处理完成后退出')
                if not self.worker_done and data.get('force') is not True:
                    raise ValueError('请先停止当前下载，再退出客户端')
                server.finish(cid,True,'客户端已退出')
                self.root.after(500,self.root.destroy)
                return
            elif action=='settings':self._open_settings()
            elif action=='choose_dir':
                chosen=data.get('path')
                if chosen and not os.path.isdir(chosen):raise ValueError('所选下载目录不存在')
                self._choose_dir(chosen)
            elif action=='open_batch':self._open_existing_batch(data.get('path'))
            elif action=='refresh':self._refresh_files()
            else:raise ValueError('未知操作')
            self._record_action(action,True,result_message)
            if action not in ('template_list','column_preview','rule_list'):
                self._publish_review(force=True)
                from .resume import checkpoint
                try:checkpoint(self)
                except OSError as exc:self._startup_notice='稿件已保存，恢复副本暂未更新：'+str(exc)
            server.finish(cid,True,result_message)
        except Exception as exc:
            self._record_action(action,False,str(exc))
            if action in ('start','stop'):
                self._review_download_error=str(exc)
                self._publish_review(force=True)
            server.finish(cid,False,str(exc))

from .task_transfer import load_view,save_view,transfer_task,transfer_done
ReviewMixin._load_view=load_view
ReviewMixin._save_view=save_view
ReviewMixin._transfer_task=transfer_task
ReviewMixin._transfer_done=transfer_done
