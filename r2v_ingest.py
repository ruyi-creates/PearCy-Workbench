"""把 R2V 三块核心解析结果接入既有任务库（主抓取默认路径）。

不改旧 parser 的 T2V / A:N 流程；只新增 R2V 任务的构造与增量同步。
"""
import copy
import csv
import io
import re

from . import identity
from .model import (ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO, ROLE_TARGET,
                    ROLE_LABELS, ST_PENDING)

_NUMBER_RE = re.compile(r'_(\d{1,3})(?:[._-]|$)')


def _number_of(url):
    name = url.rsplit('/', 1)[-1].split('?', 1)[0]
    match = _NUMBER_RE.search(name)
    return int(match.group(1)) if match else None


def _assets(parsed_task):
    assets = []
    grouped = [(role, parsed_task['references'][role])
               for role in (ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO)]
    grouped.append((ROLE_TARGET, parsed_task['targets']))
    for role, items in grouped:
        for item in items:
            number = _number_of(item['url'])
            assets.append({
                'role': role, 'url': item['url'],
                'original_filename': item.get('filename') or item['url'].rsplit('/', 1)[-1],
                'index': number, 'number_source': 'filename' if number else 'order',
                'filename_mismatch': False, 'issue': None,
                'source_order': len(assets),
                'r2v_coord': copy.deepcopy(item.get('coord') or {}),
            })
    used = {a['index'] for a in assets if a['index']}
    nxt = max(used) + 1 if used else 1
    for asset in assets:
        if asset['index'] is None:
            while nxt in used:
                nxt += 1
            asset['index'] = nxt
            used.add(nxt)
            nxt += 1
    return assets


def _issues(parsed_task):
    anomalies = parsed_task.get('anomalies') or parsed_task.get('last_anomalies') or []
    return [{'code': 'R2V_%s' % a['block'].upper(), 'severity': 'warn',
             'message': a['message']} for a in anomalies]


def _core_paste(parsed_task):
    buffer = io.StringIO(newline='')
    row = [parsed_task['sample_id'],
           '\n'.join(i['url'] for i in parsed_task['references'][ROLE_IMAGE]),
           '\n'.join(i['url'] for i in parsed_task['references'][ROLE_VIDEO]),
           '\n'.join(i['url'] for i in parsed_task['references'][ROLE_AUDIO]),
           '\n'.join(i['url'] for i in parsed_task['targets']),
           (parsed_task['manuscripts']['machine'] or {}).get('text', ''),
           (parsed_task['manuscripts']['annotated'] or {}).get('text', '')]
    csv.writer(buffer, delimiter='\t', lineterminator='\n').writerow(row)
    return buffer.getvalue()


def build_task(parsed_task):
    """把 parse_tasks 的单任务结果变成既有任务库可接受的任务。"""
    ms = parsed_task['manuscripts']
    task = {
        'task_uid': identity.make_task_uid(),
        'sample_id': parsed_task['sample_id'],
        'project': 'r2v',
        'tv2_meta': None, 'tv2_sections': None, 'mark_c_sections': None,
        'original_row': None, 'display_id': None, 'note': None,
        'mode': 'normal', 'existing_caption': (ms['annotated'] or {}).get('text', ''),
        'task_type_raw': '', 'source_pool_raw': '', 'declared_duration_raw': '',
        'declared_counts_raw': '', 'declared_counts': None,
        # 角色语义（与 parser.py 一致）：没有独立识别的原始指令时留空，
        # 机标进 machine_annotation，人工标注稿进 existing_caption。
        'original_instruction': '',
        'machine_annotation': (ms['machine'] or {}).get('text', ''),
        'assets': _assets(parsed_task),
        'issues': _issues(parsed_task),
        'url_notes': [],
        'source_index': parsed_task['row_index'],
        'source_name': parsed_task['source_name'],
        'layout': 'r2v_core',
        'raw_paste': _core_paste(parsed_task),
        'edit_history': [],
        # R2V 主流程专用：保留原始单行与三块草稿，供点选/块级回填。
        # r2v_task_id 只是可读标签；r2v_uid 才是回填唯一定位键。
        'r2v_task_id': parsed_task['task_id'],
        'r2v_uid': parsed_task.get('r2v_uid', ''),
        'r2v_raw_text': parsed_task['raw_text'],
        'r2v_blocks': {
            'references': copy.deepcopy(parsed_task['references']),
            'targets': copy.deepcopy(parsed_task['targets']),
            'manuscripts': copy.deepcopy(ms),
        },
        'r2v_anomalies': copy.deepcopy(parsed_task['anomalies']),
        'r2v_coords': {
            'id': parsed_task.get('id_coord'),
            'candidates': [copy.deepcopy(c['coord']) for c in ms['candidates']],
            'columns': copy.deepcopy(parsed_task.get('row') or []),
        },
        'r2v_rules': {},
    }
    return task


def build_tasks(parsed):
    return [build_task(t) for t in parsed['tasks']]


def draft_of(task):
    """从既有任务还原回填状态（不修改原任务）。"""
    blocks = task.get('r2v_blocks') or {}
    return {
        'task_id': task.get('r2v_task_id'),
        'r2v_uid': task.get('r2v_uid', ''),
        'sample_id': task.get('sample_id'),
        'row_index': task.get('source_index', 0),
        'raw_text': task.get('r2v_raw_text', ''),
        'references': copy.deepcopy(blocks.get('references') or {}),
        'refs_summary': {k: len(v) for k, v in (blocks.get('references') or {}).items()},
        'targets': copy.deepcopy(blocks.get('targets') or []),
        'manuscripts': copy.deepcopy(blocks.get('manuscripts') or {}),
        'last_anomalies': copy.deepcopy(task.get('r2v_anomalies') or []),
        'confirmed': set(task.get('r2v_confirmed') or ()),
        'rules': copy.deepcopy(task.get('r2v_rules') or {}),
    }


def sync_task(task, parsed_task):
    """把回填/点选后的三块写回既有任务与文稿字段，其他字段原样保留。"""
    ms = parsed_task['manuscripts']
    task['r2v_task_id'] = parsed_task['task_id']
    task['r2v_uid'] = parsed_task.get('r2v_uid', '')
    task['r2v_raw_text'] = parsed_task['raw_text']
    task['r2v_blocks'] = {
        'references': copy.deepcopy(parsed_task['references']),
        'targets': copy.deepcopy(parsed_task['targets']),
        'manuscripts': copy.deepcopy(ms),
    }
    task['r2v_anomalies'] = copy.deepcopy(
        parsed_task.get('anomalies') or parsed_task.get('last_anomalies') or [])
    task['assets'] = _assets(parsed_task)
    task['issues'] = _issues(parsed_task)
    task['original_instruction'] = ''
    task['machine_annotation'] = (ms['machine'] or {}).get('text', '')
    task['existing_caption'] = (ms['annotated'] or {}).get('text', '')
    task['raw_paste'] = _core_paste(parsed_task)
    return task
