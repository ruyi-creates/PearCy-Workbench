"""AI 初稿独立存储、采纳记录与质检指标。

AI 稿存在 _r2v_ai_drafts.json，与人工稿 _r2v_review_sections.json 完全隔离；
只有显式采纳才会写人工稿。采纳率与平均修订距离用于度量 AI 出稿质量。
"""

import difflib
import json
import os
import time

from .markc import SECTIONS

DRAFT_FILENAME = '_r2v_ai_drafts.json'


def path(root):
    return os.path.join(root, DRAFT_FILENAME) if root else None


def load(root):
    target = path(root)
    if not target or not os.path.isfile(target):
        return {}
    try:
        with open(target, encoding='utf-8') as handle:
            data = json.load(handle)
        return {str(k): v for k, v in data.items() if isinstance(v, dict)} \
            if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save(root, task_id, record):
    from .task_library import atomic_json
    from pathlib import Path
    target = path(root)
    if not target:
        raise ValueError('先开始收取，建立本题保存目录')
    data = load(root)
    data[str(task_id)] = record
    atomic_json(Path(target), data)
    return data


def make_record(sections, model, source_hash, prompt_version):
    return {
        'sections': {name: sections.get(name, '') for name in SECTIONS},
        'model': str(model or ''),
        'source_hash': str(source_hash or ''),
        'prompt_version': str(prompt_version or ''),
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'adopted': {name: False for name in SECTIONS},
    }


def mark_adopted(root, task_id, names):
    """记录哪些栏被采纳；names 为空表示仅查询，不修改。"""
    data = load(root)
    record = data.get(str(task_id))
    if not record:
        raise ValueError('本题还没有 AI 初稿')
    if names:
        allowed = set(SECTIONS)
        picked = [name for name in names if name in allowed]
        if len(picked) != len(names):
            raise ValueError('采纳栏位名称无效')
        adopted = dict(record.get('adopted') or {})
        for name in picked:
            adopted[name] = True
        record['adopted'] = adopted
        save(root, task_id, record)
    return record


def revision_distance(before, after):
    """0~1 的修订比例：0 表示完全采纳，1 表示全部重写。"""
    a, b = str(before or ''), str(after or '')
    if not a and not b:
        return 0.0
    return round(1.0 - difflib.SequenceMatcher(None, a, b).ratio(), 4)


def stats(root, task_id, final_sections=None):
    """返回本题 AI 稿的采纳率与平均修订距离。"""
    record = load(root).get(str(task_id))
    if not record:
        return {'has_draft': False, 'adopted': 0, 'total': len(SECTIONS),
                'adoption_rate': 0.0, 'avg_revision': None}
    adopted = record.get('adopted') or {}
    picked = [name for name in SECTIONS if adopted.get(name)]
    draft = record.get('sections') or {}
    distances = []
    if final_sections:
        for name in picked:
            distances.append(revision_distance(draft.get(name, ''),
                                               final_sections.get(name, '')))
    avg = round(sum(distances) / len(distances), 4) if distances else None
    return {'has_draft': True, 'adopted': len(picked), 'total': len(SECTIONS),
            'adoption_rate': round(len(picked) / len(SECTIONS), 4),
            'avg_revision': avg}
