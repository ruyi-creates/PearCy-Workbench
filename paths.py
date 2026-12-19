"""Windows 安全文件名与路径处理。

规则（来自 01_制作与验收交接.md 10.3 节）：
- 只取 URL 路径的安全 basename，不做目录穿越；
- 处理 Windows 禁用字符、保留名、过长路径与中文目录；
- 保留原始文件名与实际安全文件名的映射；
- 同名不同内容不得互相覆盖：追加短哈希后缀并更新映射。
"""

import re
from pathlib import Path, PureWindowsPath

_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {'CON', 'PRN', 'AUX', 'NUL',
             'COM1', 'COM2', 'COM3', 'COM4', 'COM5', 'COM6', 'COM7', 'COM8', 'COM9',
             'LPT1', 'LPT2', 'LPT3', 'LPT4', 'LPT5', 'LPT6', 'LPT7', 'LPT8', 'LPT9'}
_MAX_BASENAME = 80  # 字节上限另计；先按字符保守截断


def safe_basename(name, max_chars=_MAX_BASENAME):
    """把任意文件名清洗为 Windows 合法 basename。"""
    name = (name or '').strip()
    name = _FORBIDDEN.sub('_', name)
    name = name.replace('`', '').strip(' .')
    if not name:
        name = 'unnamed'
    stem, dot, ext = name.rpartition('.')
    if not dot or not stem:  # 没有扩展名或以点开头
        stem, ext = name, ''
    if stem.upper() in _RESERVED:
        stem = '_' + stem
    if len(stem) + len(ext) + 1 > max_chars:
        keep = max_chars - len(ext) - 1
        stem = stem[:max(1, keep)]
    return stem + ('.' + ext if ext else '')


def safe_dirname(name, max_chars=60):
    """目录名清洗（题目目录：第24行_cmxxx，一般无需清洗）。"""
    name = _FORBIDDEN.sub('_', (name or '').strip()).strip(' .')
    if not name:
        name = 'task'
    if name.upper() in _RESERVED:
        name = '_' + name
    return name[:max_chars]


def resolve_within(root, relative):
    """把相对路径解析到 root 内，拒绝越界。"""
    root = Path(root).resolve()
    target = (root / relative).resolve()
    if root != target and root not in target.parents:
        raise ValueError('路径越出输出目录：%s' % relative)
    return target


def collision_safe_path(dest, content_hash):
    """同名不同内容时不覆盖：追加短哈希后缀。"""
    if not dest.exists():
        return dest
    # 已存在同名文件：若内容一致由调用方复用；到这里说明内容不同。
    suffix = (content_hash or 'unknown')[:8]
    return dest.with_name('%s_%s%s' % (dest.stem, suffix, dest.suffix))


def path_length_ok(path, limit=240):
    """Windows 常规路径上限约 260，留余量。"""
    return len(str(PureWindowsPath(path))) <= limit
