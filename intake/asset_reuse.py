"""跨批次素材复用索引。

在下载根目录的所有历史批次中，按文件名建立 {文件名: [(绝对路径, 内容哈希)]} 索引。
下载器在重下之前先查索引：同名文件若在历史批次中仍存在、且内容哈希与历史 state
记录一致，则硬链接到当前批次目标路径（跨文件系统时回退为复制），实现零流量复用。

设计要点：
- 只读历史 state 的 _r2v_batch_state.json，不修改任何历史文件；
- 用文件名做 key（素材文件名来自 URL、稳定且带内容标识），命中后必须用内容哈希
  二次校验，杜绝同名不同内容串素材；
- 排除当前批次，避免自引用。
"""

import json
import os
import tempfile
from pathlib import Path

STATE_FILENAME = '_r2v_batch_state.json'
BATCH_PREFIX = 'R2V任务_'
_SKIP_SUBDIRS = {
    '附件', '视频分析', '日志', '__pycache__', '.git', 'node_modules',
    'System Volume Information', '$RECYCLE.BIN',
}


def _safe_is_dir(path):
    try:
        return path.is_dir()
    except OSError:
        return False


def _safe_is_file(path):
    try:
        return path.is_file()
    except OSError:
        return False


def _discover_batch_dirs(root, max_depth=3):
    """查找下载根目录及其子文件夹（如项目分类目录）下的所有历史批次目录。

    - 对 `PermissionError` / `OSError`（如 Linux `/tmp/systemd-private-*`、Windows 系统目录）完全容错；
    - 当 `root` 本身就是系统临时根目录（`/tmp`）时只匹配顶层 `R2V任务_*`，不递归扫描其他进程的临时目录；
    - 一旦目录自身含 `_r2v_batch_state.json`，登记后不再向下扫描其题目附件。
    """
    found = []
    seen = set()
    try:
        sys_tmp = Path(tempfile.gettempdir()).resolve()
        is_sys_tmp = root.resolve() == sys_tmp
    except OSError:
        is_sys_tmp = False
    effective_depth = 1 if is_sys_tmp else max_depth

    def walk(current, depth):
        if depth > effective_depth:
            return
        try:
            entries = list(current.iterdir())
        except OSError:
            return
        for entry in entries:
            name = entry.name
            if name.startswith('.') or name in _SKIP_SUBDIRS or name.startswith('systemd-private-'):
                continue
            if not _safe_is_dir(entry):
                continue
            try:
                resolved = entry.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            if is_sys_tmp and not name.startswith((BATCH_PREFIX, 'R2V导入_')):
                continue
            if _safe_is_file(entry / STATE_FILENAME):
                seen.add(resolved)
                found.append(entry)
            elif depth < effective_depth:
                walk(entry, depth + 1)

    walk(root, 1)
    return found


def build_index(download_root, exclude_dir=None, extra_roots=None):
    """扫描历史批次 state，返回 {文件名: [(绝对路径, sha256), ...]}。"""
    index = {}
    roots = []
    if download_root:
        roots.append(Path(download_root))
    for extra in (extra_roots or ()):
        if extra:
            roots.append(Path(extra))
    try:
        excluded = Path(exclude_dir).resolve() if exclude_dir else None
    except OSError:
        excluded = None
    batch_dirs = []
    seen_batches = set()
    for root in roots:
        if not _safe_is_dir(root):
            continue
        if _safe_is_file(root / STATE_FILENAME):
            candidates = [root]
        else:
            candidates = _discover_batch_dirs(root)
        for cand in candidates:
            try:
                res = cand.resolve()
            except OSError:
                continue
            if res not in seen_batches:
                seen_batches.add(res)
                batch_dirs.append(cand)
    for batch in batch_dirs:
        try:
            if excluded and batch.resolve() == excluded:
                continue
        except OSError:
            continue
        state_path = batch / STATE_FILENAME
        if not _safe_is_file(state_path):
            continue
        try:
            data = json.loads(state_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        records = data.get('asset_records') or {}
        for assets in records.values():
            if not isinstance(assets, dict):
                continue
            for rec in assets.values():
                if not isinstance(rec, dict):
                    continue
                sha = rec.get('sha256')
                rel = rec.get('relative_path')
                if not sha or not rel:
                    continue
                try:
                    src = (batch / rel).resolve()
                except OSError:
                    continue
                if not _safe_is_file(src):
                    continue
                index.setdefault(src.name, []).append((str(src), sha))
    return index
