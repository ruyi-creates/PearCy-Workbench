"""T2V 就地修正与块级回填（规格 §4.3 / §4.4）。

v4.7.12 返修（质检 5 组阻断问题）：

1. **落点唯一**：修正写的是「用户看得见、会复制出去的那份六栏工作稿」
   （`_review_sections`），不是只改后台的 `t2v_v2_fields`。两份同时更新，
   否则会出现「后台换了列、稿子还是原文」——用户以为改好了，粘出去还是旧稿。
2. **块由实际变化的列推导**：不再默认处理全部块；没变化就不写库、不换素材、
   不新增历史。显式传 blocks 只保留给测试与高级调用。
3. **目标视频按 URL 比较**：URL 没变就是「不变」，不替换素材对象、不动下载
   状态、不写历史；URL 真变了才换，并通知调用方重置下载记录。
4. **来源坐标只随所选块更新**：未选中的块一个字段、一列坐标都不动，
   避免「正文没变但来源列号被改了」。
5. **ID 列本批不改**：数据ID / 原始数据ID 的取列位置变化直接拒绝。
   改 ID 会变更任务身份（task_key 串起工作稿、素材、任务库），
   做不到「看似能改、实际一致」就不要留这个入口。

三条硬约束保持不变：

- 块级隔离：改参考/目标只动目标，改文稿只动 v1/v2，改质检意见只动该列。
- 人工优先：「当前工作稿值 ≠ 上一份映射产出的值」即视为人工改过，默认不覆盖。
- 无效即回退：新映射不合法直接抛错，库里一个字段都不改。
"""
from . import t2v_semantic

# 块名 → 该块负责的字段。T2V 只有一个目标视频，不套 R2V 的参考素材结构。
BLOCK_FIELDS = {
    'target': ('target',),
    'docs_v1': tuple(t2v_semantic.V1_FIELDS),
    'docs_v2': tuple(t2v_semantic.V2_FIELDS),
    'opinion': ('quality_opinion',),
}
ALL_BLOCKS = tuple(BLOCK_FIELDS)

BLOCK_LABELS = {
    'target': '目标视频',
    'docs_v1': '机标 v1 四栏',
    'docs_v2': '人标 v2 六栏',
    'opinion': '质检意见',
}

SECTION_NAMES = t2v_semantic.SECTION_NAMES
V2_NAMES = tuple(SECTION_NAMES[field] for field in t2v_semantic.V2_FIELDS)
V1_NAMES = tuple(SECTION_NAMES[field] for field in t2v_semantic.V1_FIELDS)

# 改列会变更任务身份的字段：本批不支持，明确拒绝而不是静默留下不一致。
IDENTITY_FIELDS = ('sample_id', 'raw_id')
IDENTITY_LABELS = {'sample_id': '数据ID', 'raw_id': '原始数据ID'}


def normalise_blocks(blocks):
    """把请求里的块名收敛成已知集合；未知块名直接报错，不静默忽略。"""
    if blocks in (None, '', 'all'):
        return list(ALL_BLOCKS)
    if isinstance(blocks, str):
        blocks = [blocks]
    if not isinstance(blocks, (list, tuple)):
        raise ValueError('块选择格式无效')
    wanted = []
    for name in blocks:
        if name not in BLOCK_FIELDS:
            raise ValueError('未知的块：%s（可用：%s）' % (name, '、'.join(ALL_BLOCKS)))
        if name not in wanted:
            wanted.append(name)
    if not wanted:
        raise ValueError('至少要选择一个块')
    return wanted


def _columns_from_task(task):
    """从任务的来源坐标还原当前映射，便于「只改一列」时补全其余列。

    合法键以 ALIASES 为准：v1/v2 之外还包含 raw_id / sample_id / target /
    quality_opinion，与 confirm_columns() 的校验口径一致。
    """
    columns = {}
    for field, item in ((task.get('provenance') or {}).get('fields') or {}).items():
        index = item.get('column_index')
        if isinstance(index, int) and field in t2v_semantic.ALIASES:
            columns[field] = index
    return columns


def _merge_columns(task, columns):
    """用户只提交变化列时，用当前映射补全，避免必须重填 14 项。"""
    merged = _columns_from_task(task)
    for field, index in (columns or {}).items():
        if field not in t2v_semantic.ALIASES:
            raise ValueError('未知字段：%s' % field)
        if index is None:
            merged.pop(field, None)
        elif isinstance(index, int) and index >= 0:
            merged[field] = index
        else:
            raise ValueError('字段 %s 的列号无效：%r' % (field, index))
    return merged


def _changed_fields(current, merged):
    """实际变化的字段：列号变了，或原映射里的列被移除。"""
    changed = {field for field, index in merged.items() if current.get(field) != index}
    changed.update(field for field in current if field not in merged)
    return changed


def _reject_identity(changed):
    hits = [field for field in IDENTITY_FIELDS if field in changed]
    if not hits:
        return
    raise ValueError('本批不支持修改 ID 列（%s）的取列位置：改 ID 会变更任务身份，'
                     '请重新粘贴这一行或另建任务'
                     % '、'.join(IDENTITY_LABELS[field] for field in hits))


def _resolve_blocks(blocks, changed):
    """没显式指定块时，按「哪些列真的变了」推导；没有变化就是空块。"""
    if blocks not in (None, '', 'all'):
        return normalise_blocks(blocks), False
    wanted = [name for name in ALL_BLOCKS if set(BLOCK_FIELDS[name]) & changed]
    return wanted, True


def _working_sections(task, sections):
    """当前六栏工作稿的值。

    `sections` 由调用方传入（审核台传已保存的 `_review_sections`）；
    没传时退回 `t2v_v2_fields`，让只有原稿的调用方（脚本/单测）也有口径。
    """
    source = (task.get('t2v_v2_fields') or {}) if sections is None else sections
    return {name: str((source or {}).get(name) or '') for name in V2_NAMES}


def _row_from_cells(task):
    """把保留的列还原成一行（原行没有的列补空）。"""
    cells = task.get('source_cells')
    if not isinstance(cells, dict) or not cells:
        raise ValueError('本题缺少原始行，无法就地修正；请重新粘贴这一行后再改映射')
    width = max([int(key) for key in cells] + [int((task.get('provenance') or {})
                                                 .get('record', {}).get('source_width') or 0)]) + 1
    row = [''] * width
    for key, value in cells.items():
        row[int(key)] = value
    return row


def _check_columns(task, row, columns):
    """区分两种「拿不到值」，避免把管理列静默读成空。

    - 列号在原行宽度内但没保留：该列是管理列（标注员/质检人等），明确拒绝；
    - 列号超出原行宽度：飞书导出裁掉了尾部空列，本来就没有内容，按空处理。
    """
    width = int((task.get('provenance') or {}).get('record', {}).get('source_width')
                or len(row))
    kept = {int(key) for key in (task.get('source_cells') or {})}
    blocked = sorted({i for i in (columns or {}).values()
                      if isinstance(i, int) and i < width and i not in kept})
    if blocked:
        raise ValueError('目标列 %s 未保留原值（多为表头无法识别字段的管理列），'
                         '请重新粘贴这一行后再改映射'
                         % '、'.join(str(i + 1) for i in blocked))


def _reparse(task, columns):
    """用新映射重新解析原始行，得到「如果这样映射会是什么结果」。

    只依赖 task['source_cells']（导入时保留的允许映射列），不重新读剪贴板，
    因此切题、刷新后再改映射仍然成立。
    """
    row = _row_from_cells(task)
    _check_columns(task, row, columns)
    from .parser import parse_table_text, encode_tsv_row
    text = encode_tsv_row(row)
    tasks, _notes = parse_table_text(text, task.get('source_name') or '就地修正',
                                     semantic_columns=columns)
    if not tasks:
        raise ValueError('新映射没有解析出任何任务，已保留原结果')
    return tasks[0]


def _old_raw(task, field):
    item = ((task.get('provenance') or {}).get('fields') or {}).get(field) or {}
    return str(item.get('raw') or '')


def _decide(current, old_raw, new_raw, only_empty, overwrite_manual):
    """单字段处置：返回 (是否写入, 动作名)。动作名用于前后对照。"""
    current = str(current or '')
    if current == new_raw:
        return False, 'same'
    if only_empty and current.strip():
        return False, 'keep_filled'
    # 当前值与上一份映射的产出不一致 → 有人工改动，默认不覆盖。
    if current.strip() and current.strip() != str(old_raw or '').strip() and not overwrite_manual:
        return False, 'keep_manual'
    return True, 'update'


def _target_urls(task):
    return [a.get('url') for a in (task.get('assets') or [])
            if a.get('role') == 'target_video']


def plan(task, columns, blocks=None, only_empty=False, overwrite_manual=False,
         sections=None):
    """生成修正方案，不写库。

    返回 {'blocks','derived','changes','errors','work_mode','mapping_changed',
          'noop','sections'}；`sections` 是应用后应写入的工作稿（只读预览时为 None）。
    """
    if task.get('project') != 't2v':
        raise ValueError('就地修正目前只支持 T2V 语义表任务')
    current = _columns_from_task(task)
    merged = _merge_columns(task, columns)
    changed = _changed_fields(current, merged)
    _reject_identity(changed)
    wanted, derived = _resolve_blocks(blocks, changed)

    fresh = _reparse(task, merged)
    old_prov = (task.get('provenance') or {}).get('fields') or {}
    new_prov = (fresh.get('provenance') or {}).get('fields') or {}
    working = _working_sections(task, sections)

    changes = []
    errors = []

    def record(field, label, current_value, block):
        new_value = _block_value(fresh, field, block)
        write, action = _decide(current_value, _old_raw(task, field), new_value,
                                only_empty, overwrite_manual)
        old_column = (old_prov.get(field) or {}).get('column')
        new_column = (new_prov.get(field) or {}).get('column')
        # 列没变却要写，只有一种情况：工作稿是空的（机标未产出 / 用户清空）。
        # 这时写的是「补空」，不是「换列」，对照里必须区分，否则看起来像全量重写。
        if action == 'update' and old_column == new_column and not str(current_value or '').strip():
            action = 'fill'
        changes.append({
            'field': field, 'label': label, 'action': action, 'block': block,
            'old': str(current_value or ''), 'new': str(new_value or ''),
            'old_column': old_column,
            'new_column': new_column,
            'write': bool(write),
        })
        return write

    if 'docs_v1' in wanted:
        v1 = task.get('t2v_v1_fields') or {}
        for field in t2v_semantic.V1_FIELDS:
            record(field, SECTION_NAMES[field], v1.get(SECTION_NAMES[field], ''), 'docs_v1')
    if 'docs_v2' in wanted:
        for field in t2v_semantic.V2_FIELDS:
            record(field, SECTION_NAMES[field], working.get(SECTION_NAMES[field], ''), 'docs_v2')
    if 'opinion' in wanted:
        record('quality_opinion', '质检意见', task.get('t2v_quality_opinion') or '', 'opinion')

    # 目标视频恒出现在对照里：URL 没变就必须能看见「不变」，
    # 否则用户无法判断这次修正会不会重下素材。
    old_urls = _target_urls(task)
    new_urls = _target_urls(fresh)
    target_write = False
    if not new_urls:
        target_action = 'error'
        errors.append('新映射下目标视频为空，该块不会刷新')
    elif old_urls == new_urls or 'target' not in wanted:
        target_action = 'same'
    else:
        target_action = 'update'
        target_write = True
    changes.append({
        'field': 'target', 'label': '目标视频', 'action': target_action, 'block': 'target',
        'old': '\n'.join(old_urls), 'new': '\n'.join(new_urls),
        'old_column': (old_prov.get('target') or {}).get('column'),
        'new_column': (new_prov.get('target') or {}).get('column'),
        'write': target_write,
    })

    noop = not wanted or not (changed or any(c['write'] for c in changes))
    result = {
        'blocks': wanted, 'derived': derived, 'columns': merged,
        'changes': changes, 'errors': errors,
        'mapping_changed': bool(changed), 'noop': noop,
        'work_mode': fresh.get('t2v_work_mode') or task.get('t2v_work_mode'),
        'fresh_mode': fresh.get('t2v_work_mode') or task.get('t2v_work_mode'),
        'old_mode': task.get('t2v_work_mode'),
        'sections': None, 'target_changed': False,
    }
    if 'docs_v2' in wanted:
        next_sections = dict(working)
        for item in changes:
            if item['block'] == 'docs_v2' and item['write']:
                next_sections[item['label']] = item['new']
        result['sections'] = next_sections
    return result


def _block_value(fresh, field, block):
    """从新解析结果里取某块某字段的值。"""
    if field == 'quality_opinion':
        return str(fresh.get('t2v_quality_opinion') or '')
    if block == 'docs_v1':
        return str((fresh.get('t2v_v1_fields') or {}).get(SECTION_NAMES[field]) or '')
    if block == 'docs_v2':
        return str((fresh.get('t2v_v2_fields') or {}).get(SECTION_NAMES[field]) or '')
    return ''


def apply(task, columns, blocks=None, only_empty=False, overwrite_manual=False,
          sections=None):
    """按 plan 落地，返回 (结果, 是否真有写入)。无效映射在写库前就抛错。

    没有任何有效变化时整个函数在 `plan` 之后立刻返回，任务对象一个字节都不改。
    文稿修正的落点是工作稿：`result['sections']` 必须由调用方写回 `_review_sections`，
    否则页面上的稿子仍是旧的。
    """
    result = plan(task, columns, blocks, only_empty, overwrite_manual, sections)
    if result['noop']:
        return result, False

    wanted = result['blocks']
    merged = result['columns']
    fresh = _reparse(task, merged)
    by_field = {c['field']: c for c in result['changes']}
    wrote = False

    if 'docs_v1' in wanted:
        v1 = dict(task.get('t2v_v1_fields') or {})
        for field in t2v_semantic.V1_FIELDS:
            item = by_field.get(field)
            if item and item['write']:
                v1[SECTION_NAMES[field]] = item['new']
                wrote = True
        task['t2v_v1_fields'] = v1
        # 只读机标原文按 v1 重建，避免「字段改了、原文还是旧的」。
        task['machine_annotation'] = '\n'.join(
            '%s：%s' % (name, v1.get(name, '')) for name in V1_NAMES)
    if 'docs_v2' in wanted:
        # 原稿记录必须跟新映射走（它是「人标原稿」的忠实副本），
        # 工作稿才承载人工修改；两者分开，下一次才能正确识别人工改动。
        task['t2v_v2_fields'] = {SECTION_NAMES[field]: by_field[field]['new']
                                 for field in t2v_semantic.V2_FIELDS}
        for item in result['changes']:
            if item['block'] == 'docs_v2' and item['write']:
                wrote = True
    if 'opinion' in wanted:
        item = by_field.get('quality_opinion')
        if item and item['write']:
            task['t2v_quality_opinion'] = item['new']
            wrote = True
    if 'target' in wanted:
        item = by_field.get('target')
        if item and item['write']:
            keep = [a for a in (task.get('assets') or []) if a.get('role') != 'target_video']
            task['assets'] = keep + [a for a in (fresh.get('assets') or [])
                                     if a.get('role') == 'target_video']
            result['target_changed'] = True
            wrote = True

    if wrote or result['mapping_changed']:
        # 映射与来源坐标只随所选块更新：未选块不动，避免正文没变但坐标被改。
        task['remap_columns'] = merged
        old_prov = task.get('provenance') or {}
        new_prov = (fresh.get('provenance') or {}).get('fields') or {}
        fields = dict(old_prov.get('fields') or {})
        for block in wanted:
            for field in BLOCK_FIELDS[block]:
                if field in new_prov:
                    fields[field] = new_prov[field]
        task['provenance'] = {'record': old_prov.get('record') or {},
                              'fields': fields, 'remapped': True}
        task['t2v_work_mode'] = result['work_mode']
        if task.get('tv2_meta'):
            task['tv2_meta']['v1_fields'] = dict(task.get('t2v_v1_fields') or {})
            task['tv2_meta']['v2_fields'] = dict(task.get('t2v_v2_fields') or {})
            task['tv2_meta']['quality_opinion'] = task.get('t2v_quality_opinion') or ''
            task['tv2_meta']['work_mode'] = task.get('t2v_work_mode')
        task.setdefault('edit_history', []).append({
            'kind': 'remap', 'blocks': wanted, 'columns': merged,
            'changes': [c for c in result['changes'] if c['write']],
            'mapping_changed': result['mapping_changed'],
        })
    return result, wrote
