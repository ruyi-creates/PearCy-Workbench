"""批次状态持久化与恢复。

状态文件存放在批次输出根目录：_r2v_batch_state.json（内部文件，不进附件目录）。
记录：批次ID、题目身份（task_uid + 原表行号 + 样本ID）、每个素材的安全文件名、
字节数、SHA-256、下载/校验状态。重启后可恢复列表并只重试未完成项。

2026-10-26 返修增强：
- 资产记录主键改用稳定的 task_uid（旧 v1.0.0 状态在加载时迁移，不静默清空）；
- 真实文件复检：恢复/刷新时核对磁盘文件，曾成功但已丢失/损坏的标为「本地缺失」；
- 新增 display_id / note / existing_caption / mode 字段的持久化。
"""

import json
import os
import time
import threading

from . import paths
from .identity import folder_name, make_task_uid, task_key
from .model import (SCHEMA_VERSION, ST_DECODED, ST_DOWNLOADED, ST_FAILED,
                    ST_IDENTIFIED, ST_MISSING, ST_PENDING, ST_REUSED)

STATE_FILENAME = '_r2v_batch_state.json'

# 视为「已就绪」的状态（文件在且校验通过）。
_OK_STATUSES = (ST_DOWNLOADED, ST_IDENTIFIED, ST_DECODED, ST_REUSED)
# 视为「需要（重新）下载/补下」的状态。
_NEEDS_DOWNLOAD = (ST_PENDING, ST_FAILED, None, ST_MISSING)


class BatchState:
    def __init__(self, output_root, batch_id=None, table_name=''):
        self.output_root = str(output_root)
        self.batch_id = batch_id or time.strftime('%Y%m%d_%H%M%S')
        self.table_name = table_name
        self.created_at = time.strftime('%Y-%m-%d %H:%M:%S')
        self.tasks = {}          # task_key -> task dict（可 JSON 序列化）
        self.asset_records = {}  # task_key -> {asset_uid: record}
        self.finished = False
        self._migration_done = False
        self._lock = threading.RLock()

    # ------------------------------------------------------------ identity
    def __getstate__(self):
        return {key:value for key,value in self.__dict__.items() if key!='_lock'}

    def __setstate__(self,state):
        self.__dict__.update(state);self._lock=threading.RLock()

    @staticmethod
    def task_key(task):
        return task_key(task)

    def task_dirname(self, task):
        """题目目录名：优先用持久化的 folder（稳定），否则按身份推导。"""
        return task.get('folder') or folder_name(task)

    def asset_uid(self, asset):
        return '%s#%s' % (asset['role'], asset['index'])

    def asset_safe_name(self, task, asset):
        """确定性的安全文件名分配；同一任务内清洗后重名时追加身份短哈希。"""
        import hashlib
        base = paths.safe_basename(asset['original_filename'])
        others = {paths.safe_basename(a['original_filename'])
                  for a in task['assets'] if a is not asset}
        if base not in others:
            return base
        suffix = hashlib.sha1(self.asset_uid(asset).encode('utf-8')).hexdigest()[:6]
        stem, dot, ext = base.rpartition('.')
        if dot and stem:
            return '%s_%s.%s' % (stem, suffix, ext)
        return '%s_%s' % (base, suffix)

    # ------------------------------------------------------------- records
    def get_asset_record(self, task, asset):
        with self._lock:
            record=self.asset_records.get(self.task_key(task), {}).get(self.asset_uid(asset))
            return dict(record) if record is not None else None

    def update_asset_record(self, task, asset, fields):
        key = self.task_key(task)
        with self._lock:
            rec = self.asset_records.setdefault(key, {}).setdefault(self.asset_uid(asset), {
                'role': asset['role'], 'index': asset['index'],
                'source_url': asset['url'],
                'original_filename': asset['original_filename']})
            rec.update(fields)
            rec['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')

    def register_task(self, task):
        """登记任务，确保它有稳定 task_uid 与 folder。"""
        if not task.get('task_uid'):
            task['task_uid'] = make_task_uid()
        if not task.get('folder'):
            task['folder'] = folder_name(task)
        self.tasks[self.task_key(task)] = task

    def get_task_by_key(self, key):
        return self.tasks.get(key)

    # ---------------------------------------------------------- persistence
    def to_dict(self):
        return {
            'schema_version': SCHEMA_VERSION,
            'batch_id': self.batch_id,
            'table_name': self.table_name,
            'created_at': self.created_at,
            'output_root': self.output_root,
            'finished': self.finished,
            'tasks': self.tasks,
            'asset_records': self.asset_records,
        }

    def save(self):
        path = os.path.join(self.output_root, STATE_FILENAME)
        tmp = path + '.tmp'
        with self._lock:
            with open(tmp, 'w', encoding='utf-8') as fh:
                json.dump(self.to_dict(), fh, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
            # Local recovery never depends on listing a cloud-backed directory.
            try:
                from client_paths import data_dir
                import tempfile
                cache = data_dir() / 'last_batch_snapshot.json'
                with tempfile.NamedTemporaryFile(mode='w', dir=cache.parent, suffix='.tmp', delete=False, encoding='utf-8') as handle:
                    json.dump(self.to_dict(), handle, ensure_ascii=False)
                    cache_tmp = handle.name
                os.replace(cache_tmp, cache)
            except OSError:
                import logging
                logging.exception('批次已保存，但本机恢复快照写入失败')
        return path

    @classmethod
    def load(cls, output_root):
        path = os.path.join(str(output_root), STATE_FILENAME)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, encoding='utf-8') as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return None
        # The directory the user opened is authoritative after copying a batch
        # to another computer; the stored absolute path belongs to the old host.
        state = cls(os.path.abspath(str(output_root)),
                    batch_id=data.get('batch_id'), table_name=data.get('table_name', ''))
        state.created_at = data.get('created_at', state.created_at)
        state.finished = bool(data.get('finished'))
        raw_tasks = data.get('tasks', {})
        raw_records = data.get('asset_records', {})
        state._migrate(raw_tasks, raw_records)
        return state

    def _migrate(self, raw_tasks, raw_records):
        """把旧版状态（无 task_uid）迁移到稳定身份，不丢失任何记录。"""
        migrated_tasks = {}
        remap = {}  # 旧 key -> 新 key
        for key, task in raw_tasks.items():
            if not isinstance(task, dict):
                continue
            if not task.get('task_uid'):
                # 用 (行号, 样本ID, 来源序号) 推导确定性 uid，保证同任务幂等
                seed = '%s|%s|%s' % (task.get('original_row'),
                                     task.get('sample_id'),
                                     task.get('source_index', 0))
                import hashlib
                task['task_uid'] = hashlib.sha1(seed.encode('utf-8')).hexdigest()[:12]
            if not task.get('folder'):
                task['folder'] = folder_name(task)
            # v4.5.0 曾把 T2V 的 caption_v2 误当作「待复核已有稿」入库。
            # v4.5.1 起 G 列是机标：旧状态里把该段原文搬回 machine_annotation，
            # 清空已有稿与 rescan 标记，字节不丢、不重复出现。
            if (task.get('project') == 't2v'
                    and (task.get('existing_caption') or '').strip()
                    and not (task.get('machine_annotation') or '').strip()):
                task['machine_annotation'] = task['existing_caption']
                task['existing_caption'] = ''
                task['mode'] = 'normal'
            new_key = self.task_key(task)
            migrated_tasks[new_key] = task
            if new_key != key:
                remap[key] = new_key
        # 资产记录按旧 key 重新映射到新 key
        migrated_records = {}
        for key, recs in raw_records.items():
            new_key = remap.get(key, key)
            migrated_records.setdefault(new_key, {})
            for uid, rec in recs.items():
                migrated_records[new_key][uid] = rec
        self.tasks = migrated_tasks
        self.asset_records = migrated_records
        self._migration_done = bool(remap)

    def restore_tasks(self):
        """按保存顺序还原任务列表（原表行号绑定不丢失）。"""
        return sorted(self.tasks.values(), key=lambda t: t.get('list_order', t.get('source_index', 0)))

    # ----------------------------------------------------- 真实文件复检
    def verify_files(self):
        """核对磁盘真实文件状态；曾成功但文件丢失/损坏的标为「本地缺失」。

        返回汇总：{total, ok, failed, missing, pending}。
        """
        summary = {'total': 0, 'ok': 0, 'failed': 0, 'missing': 0, 'pending': 0}
        changed = False
        for key, recs in self.asset_records.items():
            for uid, rec in recs.items():
                summary['total'] += 1
                prev = rec.get('download_status')
                rel = rec.get('relative_path')
                if not rel or prev in (ST_PENDING, None):
                    summary['pending'] += 1
                    continue
                full = os.path.join(self.output_root, rel)
                exists = os.path.isfile(full) and os.path.getsize(full) > 0
                if not exists:
                    from .row_identity import relocated_asset_path
                    moved=relocated_asset_path(self,self.tasks.get(key),rel)
                    exists=bool(moved and moved.is_file() and moved.stat().st_size>0)
                if prev in _OK_STATUSES:
                    if exists:
                        summary['ok'] += 1
                    else:
                        rec['download_status'] = ST_MISSING
                        rec['error'] = '本地文件缺失（曾下载成功，但磁盘上找不到）'
                        changed = True
                        summary['missing'] += 1
                elif prev == ST_FAILED:
                    summary['failed'] += 1
                else:
                    summary['pending'] += 1
        if changed:
            self.save()
        return summary

    def real_status(self, task, asset):
        """返回资产真实状态：磁盘存在且记录 OK → 记录状态；否则「本地缺失」。"""
        rec = self.get_asset_record(task, asset)
        if not rec or rec.get('download_status') in (ST_PENDING, None):
            return ST_PENDING
        if rec.get('download_status') == ST_FAILED:
            return ST_FAILED
        rel = rec.get('relative_path')
        if not rel:
            return rec.get('download_status')
        full = os.path.join(self.output_root, rel)
        if os.path.isfile(full) and os.path.getsize(full) > 0:
            return rec.get('download_status')
        # 兼容相对路径以「附件/」开头（未含题目目录）的旧记录/测试写法
        alt = os.path.join(self.output_root, self.task_dirname(task), rel)
        if os.path.isfile(alt) and os.path.getsize(alt) > 0:
            return rec.get('download_status')
        return ST_MISSING


def pending_assets(state, task):
    """本题中未就绪的素材：失败、从未尝试、或本地文件已缺失；已验证的不重试。"""
    records = state.asset_records.get(state.task_key(task), {})
    out = []
    for a in task['assets']:
        if (state.get_asset_record(task,a) or {}).get('skip_download'):continue
        st = state.real_status(task, a)
        if st in _NEEDS_DOWNLOAD:
            out.append(a)
    return out


def pick_retry(state, tasks):
    """挑出含有未就绪素材的任务（浅拷贝，只带未就绪素材）。"""
    picked = []
    for task in tasks:
        pending = pending_assets(state, task)
        if pending:
            clone = dict(task)
            clone['assets'] = pending
            picked.append(clone)
    return picked
