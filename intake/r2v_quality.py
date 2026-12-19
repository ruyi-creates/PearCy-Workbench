"""Whole-document R2V quality edits; original captions are never overwritten.

2026-11-21 返修（P1-A 单题坏记录隔离）：
- load() 逐题容错：某一题正文/颜色不一致只跳过该题，并在 issues 中给出题号与原因，
  不再让整份 load 抛错阻断 _publish_review；
- 原始记录一律保留：save() 只覆盖目标题，其余条目（含无法解析的坏题）原样写回，
  不静默清空、不用空稿覆盖；
- 新增 load_report() 供界面显示「哪几题坏了、卡在哪」，健康题继续工作。
"""
import json
import threading
from pathlib import Path
from .rich_text import validate_runs, build_sheet_clipboard, build_document_clipboard
from .task_library import atomic_json
FILENAME = '_r2v_quality_documents.json'
FIELD = '自然指令'
# 整份 JSON 的「读-改-写」必须串行：两题几乎同时保存时，后写者不会拿着
# 过期快照把先写者那题冲掉（v4.7.2）。
_SAVE_LOCK = threading.Lock()

def validate(value):
    if not isinstance(value, dict) or not isinstance(value.get('text'), str):
        raise ValueError('质检稿格式无效')
    text = value['text']
    if len(text) > 1_000_000:
        raise ValueError('质检稿过长')
    runs = validate_runs({FIELD:text}, {FIELD:value.get('runs')})[FIELD]
    result={'text':text, 'runs':runs}
    if 'opinion' in value:
        if not isinstance(value['opinion'],str) or len(value['opinion'])>1_000_000:raise ValueError('质检意见过长或格式无效')
        result['opinion']=value['opinion']
    return result

def _read_raw(batch):
    """读取原始 JSON 字典，不校验。文件缺失/整体损坏返回 ({}, 原因)。"""
    if not batch:return {}, None
    path = Path(batch)/FILENAME
    if not path.exists():return {}, None
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        return {}, '整份质检记录无法读取（%s）；原文件已保留，未做任何覆盖。' % exc
    if not isinstance(value, dict):
        return {}, '整份质检记录不是字典结构；原文件已保留，未做任何覆盖。'
    return value, None

def load_report(batch):
    """逐题容错加载。返回 (healthy_documents, issues, fatal_reason)。

    healthy_documents: 通过校验的 {task_key: document}
    issues: [{'key','reason'}] 坏题清单（原记录保留，不删除）
    fatal_reason: 整份文件不可读时的原因；此时 healthy 为空
    """
    raw, fatal = _read_raw(batch)
    if fatal:
        return {}, [], fatal
    healthy, issues = {}, []
    for key, document in raw.items():
        try:
            healthy[key] = validate(document)
        except (ValueError, TypeError, KeyError) as exc:
            issues.append({'key': str(key), 'reason': str(exc) or '格式无效'})
    return healthy, issues, None

def load(batch):
    """兼容旧调用：只返回健康题；坏题跳过但保留在磁盘上。

    需要知道坏题信息时用 load_report()。
    """
    healthy, _issues, _fatal = load_report(batch)
    return healthy

def versions(batch, key):
    from . import recovery
    with _SAVE_LOCK:
        return [{**entry, 'document': validate(entry['document'])}
                for entry in recovery.versions(batch, 'quality', key)]

def save(batch, key, document, initial=None, restore=False, expected=...):
    """只写目标题，保留其余条目（含坏题），避免坏题被静默清空。"""
    if not batch:raise ValueError('先抓取任务，建立保存目录')
    value_doc = validate(document)
    with _SAVE_LOCK:
        raw, fatal = _read_raw(batch)
        if fatal:
            # 整份文件已损坏：不覆盖原文件，抛错让人先处理，避免把别的题一起冲掉。
            raise ValueError(fatal)
        # Preserve the version about to be replaced. Invalid legacy records are
        # already isolated by load_report and must remain editable.
        try:
            previous = validate(raw[key]) if key in raw else initial
        except (ValueError, TypeError, KeyError):
            previous = None
        if expected is not ...:
            base = None if expected is None else validate(expected)
            actual = previous if key in raw else None
            if actual != base and actual != value_doc:
                raise ValueError('磁盘稿已变化，已阻止覆盖。请先保留当前草稿，再重新打开任务核对')
        if previous != value_doc:
            from . import recovery
            recovery.checkpoint_version(batch, 'quality', key, previous, force=restore)
        value = dict(raw)
        value[key] = value_doc
        atomic_json(Path(batch)/FILENAME, value)

def clipboard(document, target='sheet'):
    value=validate(document)
    builder=build_document_clipboard if target=='doc' else build_sheet_clipboard
    return builder({FIELD:value['text']}, {FIELD:value['runs']}, FIELD)
