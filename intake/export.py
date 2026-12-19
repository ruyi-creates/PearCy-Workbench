"""导出：发给AI.txt、任务清单、本批清单、收取结果、日志。

铁律：
- 只写允许字段（原表行号、样本ID、任务类型、M/N原文、素材编号与URL、校验状态）；
- 不写他人成稿、质检字段、姓名、完成状态；
- M/N 原文逐字保留（换行统一为LF，但不改文字、引号、尖括号与空行）；
- 原始指令为空时明确写“原表此字段为空，未补写”，不借机标或他人内容填空。
"""

import csv
import hashlib
import json
import os
import time

from . import paths
from .identity import folder_name, issue_message
from .model import (EMPTY_INSTRUCTION_TEXT, MANUAL_NAME_DEFAULT,
                    MANUAL_VERSION_DEFAULT, ROLE_AUDIO, ROLE_IMAGE, ROLE_TAGS,
                    ROLE_TARGET, ROLE_VIDEO, SCHEMA_VERSION, ST_DECODED,
                    ST_DOWNLOADED, ST_FAILED, ST_IDENTIFIED, ST_MISSING, ST_REUSED,
                    TARGET_TAG)

_OK_STATUSES = (ST_DOWNLOADED, ST_IDENTIFIED, ST_DECODED, ST_REUSED)


def _norm(text):
    """统一换行为LF，其余字节不动。"""
    return (text or '').replace('\r\n', '\n').replace('\r', '\n')


def build_send_text(task, state, manual_name=MANUAL_NAME_DEFAULT):
    """生成“发给AI.txt”内容（与交付文本样例同格式）。"""
    lines = []
    row = task.get('original_row')
    is_tv2 = task.get('project') == 't2v'
    meta = task.get('tv2_meta') or {}
    output_range = 'F–K' if meta.get('output_start') == 'F' else 'H–M'
    lines.append('原表行号：%s' % ('行号待绑定' if row is None else row))
    lines.append('样本编号：%s' % task['sample_id'])
    if is_tv2:
        lines.append('项目：T2V（TV2）')
        lines.append('片名：%s' % (meta.get('title') or '（原表为空）'))
        lines.append('内容类型：%s' % (meta.get('content_type') or '（原表为空）'))
        lines.append('播出形态：%s' % (meta.get('broadcast') or '（原表为空）'))
        lines.append('风格：%s' % (meta.get('style') or '（原表为空）'))
    lines.append('原表任务类型：%s' % (task.get('task_type_raw') or '（原表为空）'))
    lines.append('')
    if is_tv2:
        lines.append('按本聊天已提供的 T2V 现行标注口径核对本题。'
                     '下方为机标原文，逐章核对后回填 %s 六列。' % output_range)
    else:
        lines.append('按本聊天已提供的《%s》现行版本处理本题。' % manual_name)
    lines.append('')
    lines.append('=== 附件编号对应 ===')

    records = state.asset_records.get(state.task_key(task), {})
    listed = []
    for role in (ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO, ROLE_TARGET):
        assets = sorted((a for a in task['assets'] if a['role'] == role),
                        key=lambda a: a['index'])
        for asset in assets:
            rec = records.get(state.asset_uid(asset))
            status = rec.get('download_status') if rec else None
            if rec is not None and status not in _OK_STATUSES:
                continue  # 未成功下载不列入附件对应
            fname = (os.path.basename(rec['relative_path']) if rec and rec.get('relative_path')
                     else state.asset_safe_name(task, asset))
            if role == ROLE_TARGET:
                lines.append('%s：%s' % (TARGET_TAG, fname))
            else:
                lines.append('<%s%d>：%s' % (ROLE_TAGS[role], asset['index'], fname))
            listed.append((role, asset, fname, rec))

    lines.append('')
    if is_tv2:
        # T2V 原表没有「原始指令」列，明确写「不适用」，绝不拿机标回填填空。
        lines.append('=== 原始指令（本题不适用） ===')
        lines.append('T2V 原表未提供原始指令，未补写。')
        lines.append('')
        lines.append('=== 机标原文（待核对） ===')
        lines.append(_norm(task.get('machine_annotation') or ''))
        lines.append('')
        lines.append('（以上机标按 ## 基调 / 场景 / 主体 / 画面元素 / 总结 / 自然指令 '
                     '六章核对，修订结果回填原表 %s 六列。空章节保留为空。'
                     '）' % output_range)
    else:
        instruction = task.get('original_instruction') or ''
        lines.append('=== 原始指令（原表M列，原文） ===')
        lines.append(_norm(instruction) if instruction.strip() else EMPTY_INSTRUCTION_TEXT)
        lines.append('')
        lines.append('=== 机标（原表N列，原文，待核实） ===')
        lines.append(_norm(task.get('machine_annotation') or ''))

    # 回扫模式：独立的「已有 caption」段落，明确标为待复核稿，绝不冒充正确答案或机标。
    # T2V 不走回扫：caption_v2 已是机标原文，核对稿是产出而非输入，不重复输出。
    if (not is_tv2) and task.get('mode') == 'rescan' and (task.get('existing_caption') or '').strip():
        lines.append('')
        lines.append('=== 已有caption（回扫带入，待复核的已有稿，非正确答案） ===')
        lines.append(_norm(task.get('existing_caption')))
        lines.append('（以上为历史已有稿，仅作复核参考；机标与原始指令以本题上方为准。）')

    missing = _missing_notes(task, state)
    if missing:
        lines.append('')
        lines.append('=== 本题缺项 ===')
        lines.extend(missing)

    text = '\n'.join(lines)
    if not text.endswith('\n'):
        text += '\n'
    return text, listed


def _missing_notes(task, state):
    notes = []
    records = state.asset_records.get(state.task_key(task), {}) if state else {}
    for asset in sorted(task['assets'], key=lambda a: (a['role'], a['index'])):
        rec = records.get(state.asset_uid(asset))
        status = state.real_status(task, asset) if state else (rec.get('download_status') if rec else None)
        if rec is not None and status == ST_FAILED:
            notes.append('<%s%d>（%s）未下载成功：%s'
                         % (ROLE_TAGS.get(asset['role'], asset['role']), asset['index'],
                            asset['original_filename'], rec.get('error') or '未知原因'))
        elif status == ST_MISSING:
            notes.append('<%s%d>（%s）本地文件缺失：曾下载成功但磁盘上找不到，需补下。'
                         % (ROLE_TAGS.get(asset['role'], asset['role']), asset['index'],
                            asset['original_filename']))
    for issue in task.get('issues', []):
        if issue.get('severity') == 'block':
            notes.append(issue['message'])
    return notes


def write_send_text(task, state, task_dir, manual_name=MANUAL_NAME_DEFAULT):
    text, _ = build_send_text(task, state, manual_name)
    path = os.path.join(task_dir, '发给AI.txt')
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    return path, text


def build_task_manifest(task, state, task_dir, manual_name=MANUAL_NAME_DEFAULT,
                        manual_version=MANUAL_VERSION_DEFAULT):
    records = state.asset_records.get(state.task_key(task), {})
    assets = []
    for asset in sorted(task['assets'], key=lambda a: (a['role'], a['index'])):
        rec = records.get(state.asset_uid(asset), {})
        assets.append({
            'role': asset['role'],
            'index': asset['index'],
            'source_url': asset['url'],
            'original_filename': asset['original_filename'],
            'safe_filename': state.asset_safe_name(task, asset),
            'relative_path': rec.get('relative_path'),
            'download_status': rec.get('download_status'),
            'validation_status': rec.get('validation_status'),
            'bytes': rec.get('bytes'),
            'sha256': rec.get('sha256'),
            'error': rec.get('error'),
            'validation_notes': rec.get('validation_notes'),
            'filename_mismatch': asset.get('filename_mismatch', False),
            'number_source': asset.get('number_source'),
        })
    issues = [dict(i, message=issue_message(task, i['message'])) for i in task.get('issues', [])]
    for asset in task['assets']:
        if asset.get('issue'):
            issues.append({'code': 'ASSET_NOTE', 'severity': 'warn',
                           'message': '%s %s：%s' % (asset['role'], asset['index'], asset['issue'])})
    return {
        'schema_version': SCHEMA_VERSION,
        'batch_id': state.batch_id,
        'original_row': task.get('original_row'),
        'sample_id': task['sample_id'],
        'task_type_raw': task.get('task_type_raw'),
        'declared_duration_raw': task.get('declared_duration_raw'),
        'declared_counts_raw': task.get('declared_counts_raw'),
        'original_instruction': task.get('original_instruction'),
        'machine_annotation': task.get('machine_annotation'),
        'project': task.get('project', 'r2v'),
        'tv2_meta': task.get('tv2_meta'),
        'tv2_sections': task.get('tv2_sections'),
        'mode': task.get('mode', 'normal'),
        'existing_caption': task.get('existing_caption', ''),
        'original_instruction_sha256_utf8':
            hashlib.sha256((task.get('original_instruction') or '').encode('utf-8')).hexdigest(),
        'machine_annotation_sha256_utf8':
            hashlib.sha256((task.get('machine_annotation') or '').encode('utf-8')).hexdigest(),
        'manual_reference': {'name': manual_name, 'version': manual_version},
        'assets': assets,
        'issues': issues,
        'exported_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


def write_task_manifest(task, state, task_dir, **kw):
    manifest = build_task_manifest(task, state, task_dir, **kw)
    path = os.path.join(task_dir, '任务清单.json')
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    return path, manifest


def build_batch_manifest(state, tasks):
    summary = {'tasks': len(tasks), 'files': 0, 'ok': 0, 'failed': 0, 'pending': 0}
    task_entries = []
    for task in tasks:
        records = state.asset_records.get(state.task_key(task), {})
        entry = {
            'original_row': task.get('original_row'),
            'sample_id': task['sample_id'],
            'folder': state.task_dirname(task),
            'assets_total': len(task['assets']),
            'assets_ok': sum(1 for r in records.values()
                             if r.get('download_status') in _OK_STATUSES),
            'assets_failed': sum(1 for r in records.values()
                                 if r.get('download_status') == ST_FAILED),
            'issues': [issue_message(task, i['message']) for i in task.get('issues', [])],
        }
        summary['files'] += entry['assets_total']
        summary['ok'] += entry['assets_ok']
        summary['failed'] += entry['assets_failed']
        task_entries.append(entry)
    summary['pending'] = summary['files'] - summary['ok'] - summary['failed']
    return {
        'schema_version': SCHEMA_VERSION,
        'batch_id': state.batch_id,
        'table_name': state.table_name,
        'created_at': state.created_at,
        'output_root': state.output_root,
        'summary': summary,
        'tasks': task_entries,
    }


def write_batch_manifest(state, tasks, root):
    manifest = build_batch_manifest(state, tasks)
    path = os.path.join(root, '本批清单.json')
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    return path, manifest


def write_result_report(state, tasks, root, manual_name=MANUAL_NAME_DEFAULT):
    manifest = build_batch_manifest(state, tasks)
    lines = ['# PearCy 收取结果', '',
             '- 批次：%s' % state.batch_id,
             '- 输出目录：%s' % root,
             '- 生成时间：%s' % time.strftime('%Y-%m-%d %H:%M:%S'),
             '- 题目：%d；素材：%d；就绪：%d；失败：%d；未完成：%d'
             % (manifest['summary']['tasks'], manifest['summary']['files'],
                manifest['summary']['ok'], manifest['summary']['failed'],
                manifest['summary']['pending']),
             '', '## 逐题状态', '']
    for entry in manifest['tasks']:
        row = entry.get('original_row')
        label = '第%s行' % row if row is not None else '行号待绑定'
        lines.append('### %s %s' % (label, entry['sample_id']))
        lines.append('- 素材就绪 %d/%d，失败 %d'
                     % (entry['assets_ok'], entry['assets_total'], entry['assets_failed']))
        for issue in entry['issues']:
            lines.append('- 待核：%s' % issue)
        lines.append('')
    lines.append('## 说明')
    lines.append('- “已下载/可识别/完整解码”是不同状态，本工具不把已下载当作解码通过。')
    lines.append('- 上传与发送由用户在聊天中手动选择实际文件完成，本工具不自动上传。')
    lines.append('- 标注规则以现行《%s》为准，每题发送文本只含简短引用。' % manual_name)
    path = os.path.join(root, '收取结果.md')
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join(lines) + '\n')
    return path


TV2_ARCHIVE_NAME = 'T2V核对稿_六列.tsv'


def build_tv2_row_tsv(sections):
    """T2V 单行六列 TSV（无表头、无样本ID），供选中飞书 H2 直接粘贴。"""
    from .parser import tv2_row_tsv
    return tv2_row_tsv(sections)


def write_tv2_archive(root, rows):
    """每批留一份六列核对稿存档（含表头与样本ID，便于追溯与补填）。

    rows: [(sample_id, sections_dict), ...]，按传入顺序写出行。
    表头使用原表 H~M 的列名；正文单元格沿用标准 TSV 引号规则。
    """
    from .parser import TV2_SECTIONS, TV2_COLUMN_NAMES
    path = os.path.join(root, TV2_ARCHIVE_NAME)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8-sig', newline='') as fh:
        writer = csv.writer(fh, delimiter='\t', lineterminator='\n',
                            quoting=csv.QUOTE_MINIMAL)
        writer.writerow(['样本ID'] + list(TV2_COLUMN_NAMES))
        for sample_id, sections in rows:
            writer.writerow([sample_id] + [(sections or {}).get(name, '')
                                           for name in TV2_SECTIONS])
    os.replace(tmp, path)
    return path


class BatchLogger:
    """批次日志：只记允许字段与错误，不记 M/N 全文与他人成稿。"""

    def __init__(self, root, batch_id):
        os.makedirs(os.path.join(root, '日志'), exist_ok=True)
        self.path = os.path.join(root, '日志', '收取日志_%s.txt' % batch_id)
        self._fh = open(self.path, 'a', encoding='utf-8', newline='\n')

    def log(self, message):
        try:
            self._fh.write('%s %s\n' % (time.strftime('%H:%M:%S'), message))
            self._fh.flush()
        except (OSError, ValueError):
            pass  # 日志已关闭或不可写时不阻断主流程

    def close(self):
        try:
            self._fh.close()
        except Exception:
            pass
