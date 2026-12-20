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
from pathlib import Path

STATE_FILENAME = '_r2v_batch_state.json'
BATCH_PREFIX = 'R2V任务_'


_SKIP_SUBDIRS = {'附件', '视频分析', '日志', '__pycache__', '.git', 'node_modules'}


def _discover_batch_dirs(root, max_depth=3):
    """查找下载根目录及其子文件夹（如项目分类目录）下的所有历史批次目录。

    一旦某个目录自身包含 `_r2v_batch_state.json`，即登记为批次目录且不再向下递归其题目附件，
    保证在成百上千题的素材目录下也能毫秒级返回。
    """
    found = []
    seen = set()

    def walk(current, depth):
        if depth > max_depth:
            return
        try:
            entries = list(current.iterdir())
        except OSError:
            return
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith('.') or entry.name in _SKIP_SUBDIRS:
                continue
            try:
                resolved = entry.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            if (entry / STATE_FILENAME).is_file():
                seen.add(resolved)
                found.append(entry)
            elif depth < max_depth:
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
        if not root.is_dir():
            continue
        if (root / STATE_FILENAME).is_file():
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
        if not state_path.is_file():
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
                if not src.is_file():
                    continue
                index.setdefault(src.name, []).append((str(src), sha))
    return index
