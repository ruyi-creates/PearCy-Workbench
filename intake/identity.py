"""原表行号绑定与批次身份。

规则（来自 01_制作与验收交接.md 第 8 节 + 2026-10-26 返修要求）：
- 内部任务身份固定为 task_uid（创建时生成一次，持久保存）；
- 原表行号 original_row 是面向用户的主标识，可纠正，不进入身份；
- 显示编号 display_id 与备注 note 是自由文本（如「24-返修」「A组」「周一回扫」），
  与原表数字行号分开存储，不把备注冒充原表行号；
- 修改 display_id / note / original_row 不得造成素材串题、历史丢失或重新下载；
- 非连续行号保持逐题对应；重复粘贴完全相同任务提示已存在并复用；
  同样本但内容有变时提示版本差异，不静默覆盖。
"""

import hashlib
import os
import re

_ROW_TOKEN_RE = re.compile(r'^\d+$')
_RANGE_RE = re.compile(r'^(\d+)\s*[-~—–]\s*(\d+)$')


class RowNumberError(Exception):
    """行号输入存在明确问题（数量不符/重复/非数字）。"""


def make_task_uid():
    import uuid
    return uuid.uuid4().hex[:12]


def task_key(task):
    """本批次内资产记录与主键。优先用 task_uid；旧状态无 uid 时回退 row|sample。"""
    uid = task.get('task_uid')
    if uid:
        return 'u:%s' % uid
    return '%s|%s' % (task.get('original_row'), task.get('sample_id'))


def content_signature(task):
    """判定「完全相同任务」的内容指纹：样本ID + 素材URL集合 + 原文/机标/caption。"""
    urls = tuple(sorted(a.get('url', '') for a in task.get('assets', [])))
    project_fields = []
    if task.get('project') == 't2v':
        project_fields = ['t2v', (task.get('tv2_meta') or {}).get('output_start', 'H')]
        project_fields.extend(sorted(a['fallback_url'] for a in task.get('assets', [])
                                     if a.get('fallback_url')))
    blob = '\x1f'.join([
        str(task.get('sample_id', '')),
        str(task.get('project_id', '')),
        '\x1e'.join(urls),
        (task.get('original_instruction') or ''),
        (task.get('machine_annotation') or ''),
        (task.get('existing_caption') or ''),
        *project_fields,
    ])
    return hashlib.sha1(blob.encode('utf-8')).hexdigest()


def content_diff(old, new):
    """比较两任务内容，返回人类可读的差异点列表。"""
    diffs = []
    if old.get('original_row') != new.get('original_row'):
        diffs.append('原表行号 %s → %s'
                     % (old.get('original_row'), new.get('original_row')))
    if old.get('sample_id') != new.get('sample_id'):
        diffs.append('样本ID %s → %s'
                     % (old.get('sample_id'), new.get('sample_id')))
    o_urls = {a.get('url') for a in old.get('assets', [])}
    n_urls = {a.get('url') for a in new.get('assets', [])}
    if o_urls != n_urls:
        added = n_urls - o_urls
        removed = o_urls - n_urls
        if added:
            diffs.append('新增 %d 个素材链接' % len(added))
        if removed:
            diffs.append('缺少原 %d 个素材链接' % len(removed))
    if (old.get('original_instruction') or '') != (new.get('original_instruction') or ''):
        diffs.append('原始指令发生变化')
    if (old.get('machine_annotation') or '') != (new.get('machine_annotation') or ''):
        diffs.append('机标发生变化')
    if (old.get('existing_caption') or '') != (new.get('existing_caption') or ''):
        diffs.append('已有caption发生变化')
    return diffs


def find_duplicate(tasks, candidate):
    """在当前任务列表中查找与 candidate 内容完全相同的任务（同一样本且内容一致）。"""
    sig = content_signature(candidate)
    for t in tasks:
        if t is candidate:
            continue
        if content_signature(t) == sig:
            return t
    return None


def folder_name(task):
    """题目目录名：第{行号}_{样本ID}_{uid8}；行号未绑定时显式标注，不伪装。

    uid 保证重名安全与路径稳定；行号只是可读前缀，编辑行号会触发目录重命名。
    """
    row = task.get('original_row')
    sample = task.get('sample_id', 'unknown')
    uid = (task.get('task_uid') or '')[:8]
    # 行号可能来自外部任务包或历史脏数据；非整数不得让启动崩在 %d 上。
    try:
        if isinstance(row, bool) or row is None:raise ValueError
        number = int(row)
        if number <= 0 or str(number) != str(row).strip():raise ValueError
        prefix = '第%d行' % number
    except (TypeError, ValueError, OverflowError):
        prefix = '行号待绑定'
    if uid:
        return '%s_%s_%s' % (prefix, sample, uid)
    return '%s_%s' % (prefix, sample)


def _folder_prefix(folder):
    """从目录名还原行号前缀（仅用于重命名比对）。"""
    return folder


def rename_task_dir(state, task, new_row):
    """编辑原表行号后，把磁盘目录与所有相对路径同步重命名（最佳努力）。

    返回 (ok, message)。身份 task_uid 不变，因此素材不会串题或重下。
    """
    old_folder = task.get('folder') or folder_name(task)
    old_path = os.path.join(state.output_root, old_folder) if state.output_root else None
    task['original_row'] = new_row
    new_folder = folder_name(task)
    if new_folder == old_folder or not state.output_root:
        task['folder'] = new_folder
        return True, '行号已更新（目录名暂未变动）。'
    new_path = os.path.join(state.output_root, new_folder)
    if os.path.isdir(old_path) and not os.path.exists(new_path):
        try:
            os.rename(old_path, new_path)
        except OSError as exc:
            return False, '目录重命名失败：%s（行号已记录，但磁盘目录仍用原名）' % exc
    task['folder'] = new_folder
    # 更新本题所有资产相对路径的前缀
    key = task_key(task)
    for rec in state.asset_records.get(key, {}).values():
        rel = rec.get('relative_path')
        if rel and rel.startswith(old_folder + os.sep):
            rec['relative_path'] = new_folder + os.sep + rel[len(old_folder) + 1:]
    return True, '行号已更新，附件目录已同步为 %s。' % new_folder


def parse_row_numbers(text):
    """解析用户输入的行号文本，返回 (rows, notes)。

    支持中文逗号、英文逗号、空格、换行、分号分隔；
    连续范围（如 24-30）只在用户明确输入时才展开。
    """
    if text is None or not str(text).strip():
        return [], []
    notes = []
    rows = []
    raw_tokens = re.split(r'[，,、;；\s]+', str(text).strip())
    bad = []
    for token in raw_tokens:
        if not token:
            continue
        if _ROW_TOKEN_RE.match(token):
            rows.append(int(token))
            continue
        m = _RANGE_RE.match(token)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            if hi < lo:
                lo, hi = hi, lo
            expanded = list(range(lo, hi + 1))
            if len(expanded) > 200:
                bad.append('%s（展开超过200行，疑似误输入）' % token)
                continue
            rows.extend(expanded)
            notes.append('行号范围 %s 已按输入展开为 %d 行。' % (token, len(expanded)))
            continue
        bad.append(token)
    if bad:
        raise RowNumberError('行号含有无法识别的内容：%s。请只输入原表左侧数字，'
                             '用逗号或换行分隔。' % '、'.join(bad))
    seen, dup = set(), []
    for r in rows:
        if r in seen and r not in dup:
            dup.append(r)
        seen.add(r)
    if dup:
        raise RowNumberError('行号重复：%s。同一批次内原表行号不能重复，请核对后重试。'
                             % '、'.join(str(d) for d in dup))
    return rows, notes


def bind_row_numbers(tasks, row_text):
    """把用户提供的行号按输入顺序绑定到题目。返回 (bindings, notes)。"""
    rows, notes = parse_row_numbers(row_text)
    if not tasks and not rows:
        return [], notes
    if len(rows) != len(tasks):
        raise RowNumberError(
            '识别到 %d 题，但提供了 %d 个原表行号。请为每题提供一个行号'
            '（当前：%s），工具不会自行猜补。'
            % (len(tasks), len(rows),
               '、'.join(str(r) for r in rows) if rows else '空'))
    bindings = []
    for task, row in zip(tasks, rows):
        task['original_row'] = row
        bindings.append({'original_row': row, 'sample_id': task['sample_id'],
                         'task_uid': task.get('task_uid')})
    return bindings, notes


def check_batch_conflicts(tasks):
    """检查批次内冲突：同一样本ID出现多次且内容不一致。"""
    issues = []
    by_sample = {}
    for t in tasks:
        by_sample.setdefault(t['sample_id'], []).append(t)
    for sample_id, group in by_sample.items():
        if len(group) < 2:
            continue
        signatures = {content_signature(t) for t in group}
        if len(signatures) == 1:
            issues.append({'code': 'DUPLICATE_TASK', 'severity': 'info',
                           'message': '样本 %s 在粘贴中重复出现且内容相同，已合并为一条。'
                                      % sample_id})
        else:
            issues.append({'code': 'SAMPLE_CONFLICT', 'severity': 'block',
                           'message': '样本 %s 对应多条不同内容（行号 %s），'
                                      '已阻止冲突项导出，请人工核对。'
                                      % (sample_id,
                                         '、'.join(str(t.get('original_row')) for t in group))})
    return issues


def issue_message(task, message):
    """Render persisted paste-relative warnings using the current row binding."""
    import re
    match = re.match(r'^第[0-9]+行\s+', message)
    if not match:
        return message
    row = task.get('original_row')
    label = '第%s行' % row if row is not None else '行号待绑定'
    return label + ' · ' + message[match.end():]


def row_from_header(header, cells):
    """Bind a physical sheet row only when the heading explicitly identifies it."""
    labels = {'行号', '原表行号', '表格行号'}
    cols = [i for i, value in enumerate(header or []) if str(value).strip() in labels]
    if len(cols) == 1 and cols[0] < len(cells):
        value = str(cells[cols[0]]).strip()
        if value.isdecimal() and int(value) > 0:
            return int(value)
    return None
