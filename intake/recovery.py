"""固定目录恢复日志（P1-B）。

服务每次启动随机端口，localStorage 按 origin 隔离，跨重启不可靠。这里把未落盘
的编辑检查点写到固定的用户数据目录，按「批次 / 任务 / 稿件类型」区分：

    <data_dir>/recovery/<batch_id>/<kind>__<task_key>.json

- 编辑期间前端定时写检查点（recovery_checkpoint），且一律在正式保存之前落盘；
- 正式保存成功后立刻清理对应检查点（recovery_clear / 保存动作内部清理），
  前端在保存成功后再补清一次，避免「保存完成后才抵达的检查点」变成假未落盘；
- 崩溃、断电或保存失败后重开，pending() 列出哪些内容还没落盘；
- 执行恢复前，snapshot() 把恢复前的磁盘内容另存到 history/，恢复可回溯。

只保存稿件正文/颜色/意见，不保存素材或凭据；文件名做安全清洗，不写绝对路径。
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path

from client_paths import data_dir

KINDS = ('quality', 'sections', 'draft', 'markers')

def _root():
    root = data_dir() / 'recovery'
    root.mkdir(parents=True, exist_ok=True)
    return root

def batch_key(batch_dir):
    """批次标识：可读目录名 + 绝对路径哈希。

    只按目录名会让两个不同路径下的同名批次共用恢复日志，造成串题；
    直接在文件名里写完整路径又会泄露本机目录。这里保留清洗后的目录名，
    再用绝对路径哈希隔离同名批次。
    """
    if not batch_dir:
        return None
    raw = os.path.abspath(os.path.expanduser(str(batch_dir)))
    name = re.sub(r'[^A-Za-z0-9._-]', '_', Path(raw).name)[:48].strip('._') or 'batch'
    digest = hashlib.sha1(os.path.normcase(raw).encode('utf-8')).hexdigest()[:12]
    return '%s_%s' % (name, digest)

def _safe_key(value):
    # Windows 文件名不允许冒号；任务键是 u:<uid>，必须清洗后再落盘。
    text = re.sub(r'[^A-Za-z0-9._-]', '_', str(value or ''))[:160]
    return text or 'unknown'

def _path(batch_dir, kind, task_key):
    if kind not in KINDS:
        raise ValueError('未知恢复类型：%s' % kind)
    bid = batch_key(batch_dir)
    if not bid:
        raise ValueError('尚未建立批次，无法写恢复日志')
    folder = _root() / bid
    folder.mkdir(parents=True, exist_ok=True)
    return folder / ('%s__%s.json' % (kind, _safe_key(task_key)))

def record(batch_dir, kind, task_key, payload, batch_path=None):
    """写一条恢复检查点（原子）。

    只记录批次标识与相对信息，不写本机绝对路径：换机器或移动批次目录后
    检查点不会因为路径不同而失去意义，也不会把目录结构带进数据目录。
    """
    path = _path(batch_dir, kind, task_key)
    entry = {
        'kind': kind,
        'task_key': str(task_key),
        'batch_key': batch_key(batch_dir),
        'saved_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'payload': payload,
    }
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(entry, ensure_ascii=False), encoding='utf-8')
    os.replace(temporary, path)
    return path

def clear(batch_dir, kind, task_key):
    try:
        path = _path(batch_dir, kind, task_key)
    except ValueError:
        return False
    removed = False
    try:
        path.unlink()
        removed = True
    except FileNotFoundError:
        removed = False
    except OSError:
        return False
    _prune_empty_folder(path.parent)
    return removed


def _prune_empty_folder(folder):
    """清理已经没有任何检查点的批次目录，避免恢复目录按批次无限堆积。"""
    try:
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    except OSError:
        pass


def history(batch_dir):
    """恢复前备份目录：<data_dir>/recovery/history/<batch_key>/。"""
    bid = batch_key(batch_dir)
    if not bid:
        return None
    folder = _root() / 'history' / bid
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def snapshot(batch_dir, kind, task_key, value):
    """把「恢复前」的磁盘内容另存一份，保证恢复操作可回溯。

    与检查点分开存放，不会出现在 pending() 里，因此不会挡住保存屏障。
    """
    folder = history(batch_dir)
    if not folder:
        return None
    if kind not in KINDS:
        raise ValueError('未知恢复类型：%s' % kind)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    path = folder / ('%s__%s__%s.json' % (kind, _safe_key(task_key), stamp))
    path.write_text(json.dumps({'kind': kind, 'task_key': str(task_key),
                                'saved_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                                'payload': value}, ensure_ascii=False), encoding='utf-8')
    return path

def pending(batch_dir):
    """列出本批次尚未清理的检查点摘要（不含正文，避免诊断日志带原文）。"""
    bid = batch_key(batch_dir)
    if not bid:
        return []
    folder = _root() / bid
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob('*.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        try:
            age = max(0.0, time.time() - path.stat().st_mtime)
        except OSError:
            age = 0.0
        out.append({
            'kind': data.get('kind'),
            'task_key': data.get('task_key'),
            'saved_at': data.get('saved_at'),
            'batch_key': data.get('batch_key'),
            # 正在自动保存的检查点不当作「崩溃恢复」提示；超过 3 秒仍未清理
            # 才说明保存失败或进程异常退出。状态签名只在翻转时变化。
            'stale': age >= 3.0,
        })
    return out

def read(batch_dir, kind, task_key):
    try:
        path = _path(batch_dir, kind, task_key)
    except ValueError:
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def version_path(batch_dir, kind, task_key):
    if kind not in KINDS or not batch_dir:
        raise ValueError('尚未建立稿件历史目录')
    folder = history(batch_dir) / (kind + '-versions')
    folder.mkdir(exist_ok=True)
    return folder / (hashlib.sha256(task_key.encode('utf-8')).hexdigest() + '.json')


def versions(batch_dir, kind, task_key):
    if not batch_dir:
        return []
    path = version_path(batch_dir, kind, task_key)
    if not path.is_file():
        return []
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, list):
        raise ValueError('稿件历史记录无法读取')
    return value


def checkpoint_version(batch_dir, kind, task_key, document, force=False):
    if not document:
        return
    entries = versions(batch_dir, kind, task_key)
    if entries and entries[0]['document'] == document:
        return
    now = time.time()
    if entries and not force and now - entries[0]['time'] < 120:
        return
    entries.insert(0, {'time': now, 'document': document})
    entries = entries[:12]
    while len(entries) > 1 and len(json.dumps(entries, ensure_ascii=False).encode('utf-8')) > 1_300_000:
        entries.pop()
    from .task_library import atomic_json
    atomic_json(version_path(batch_dir, kind, task_key), entries)
