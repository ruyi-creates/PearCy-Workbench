"""R2V 块级回填（规格 §7.3 / §7.4 + 返修质检意见 §3）。

核心承诺：
1. 文件、原始解析结果、其他映射和进度全部保留；不删除任务、不重新上传。
2. 多任务批次以 task_id + block 为作用域，绝不修改同批其他任务。
3. 改哪块只重算哪块，人工确认/修改的值默认保护。
4. 新规则无效时保留上一份有效规则，不进入不可恢复状态。
5. 草稿可序列化，服务端保存，前端只拿 draft_id + 精简预览。
"""
import copy

from .r2v_core import parse_core, parse_tasks, preview_core, preview_task

BLOCKS = ('references', 'targets', 'manuscripts')


def _block_snapshot(state, multi=False):
    refs = copy.deepcopy(state.get('references', {}))
    result = {
        'references': refs,
        'refs_summary': {k: len(v) if isinstance(v, list) else 0
                         for k, v in refs.items()},
        'targets': copy.deepcopy(state.get('targets', [])),
        'manuscripts': {'machine': None, 'annotated': None, 'ambiguous': False,
                        'candidates': [], **copy.deepcopy(state.get('manuscripts', {}))},
        'anomalies': copy.deepcopy(state.get('last_anomalies', [])),
    }
    if multi:
        result.update({'task_id': state.get('task_id'),
                       'sample_id': state.get('sample_id'),
                       'row_index': state.get('row_index', 0)})
    return result


def _apply_blocks(target, parsed, *, blocks, only_empty, protected, tokens, rules):
    """把解析结果按块写入单个任务（工作副本），返回变更块列表。"""
    changed = []

    def path_in(block, *parts):
        return '%s[%s]' % (block, '].'.join(str(p) for p in parts))

    if 'references' in blocks:
        current = target.setdefault('references', {})
        for role, items in parsed['references'].items():
            path = path_in('references', role)
            if any(p == path or p.startswith(path + '[') or p.startswith(path + '.')
                   for p in protected):
                continue
            if only_empty and current.get(role):
                continue
            if current.get(role) != items:
                current[role] = copy.deepcopy(items)
                changed.append('references.%s' % role)

    if 'targets' in blocks:
        target_protected = any(p.startswith('targets[') for p in protected)
        if not target_protected and not (only_empty and target.get('targets')):
            if target.get('targets', []) != parsed['targets']:
                target['targets'] = copy.deepcopy(parsed['targets'])
                changed.append('targets')

    if 'manuscripts' in blocks:
        current = target.setdefault('manuscripts', {})
        for key in ('machine', 'annotated'):
            path = path_in('manuscripts', key)
            if path in protected:
                continue
            if only_empty and (current.get(key) or {}).get('text'):
                continue
            value = copy.deepcopy(parsed['manuscripts'][key])
            if current.get(key) != value:
                current[key] = value
                changed.append('manuscripts.%s' % key)
        current['ambiguous'] = parsed['manuscripts']['ambiguous']
        current['candidates'] = copy.deepcopy(parsed['manuscripts']['candidates'])

    existing = [a for a in target.get('last_anomalies', [])
                if a.get('block') not in blocks]
    target['last_anomalies'] = existing + [a for a in parsed['anomalies']
                                           if a.get('block') in blocks]
    return changed


def apply_rules(state, raw_text, *, blocks=None, only_empty=False,
                protected=None, tokens=None, source_name='', task_id=None, rules=None):
    """按当前规则对指定任务的指定块局部回填。

    state 含 tasks 列表时按 task_id 精确定位（多任务批次）；否则回填单任务 state。
    任何异常都不会留下“改了一半”的任务。
    """
    blocks = set(blocks or BLOCKS)
    if not blocks.issubset(set(BLOCKS)):
        raise ValueError('未知块：%s' % ','.join(blocks - set(BLOCKS)))
    if protected is None:
        protected = state.get('confirmed', ())
    protected = set(protected or ())
    raw = raw_text if raw_text is not None else state.get('raw_text', '')

    working = copy.deepcopy(state)
    multi = isinstance(working.get('tasks'), list) and bool(working['tasks'])
    before_task = None
    if multi:
        tid = task_id or working.get('active_task_id')
        if not tid:
            raise ValueError('多任务批次回填必须指定 task_id。')
        # 唯一定位键优先用 r2v_uid（内容身份），其次可读 task_id；
        # 仅当 uid 缺失时才退回 task_id，避免同名样本误伤先加入的任务。
        target = next((t for t in working['tasks'] if t.get('r2v_uid') == tid), None)
        if target is None:
            # 兼容旧调用方的可读 task_id：仅当它在批次中唯一时才回退，
            # 同名多条时拒绝，避免修正落到先加入的任务（P0-2）。
            legacy = [t for t in working['tasks'] if t.get('task_id') == tid]
            if len(legacy) == 1:
                target = legacy[0]
        if target is None:
            message = '任务不在当前批次中，未修改任何任务。'
            state.setdefault('refill_errors', []).append(message)
            return {'ok': False, 'error': message, 'changed': [],
                    'preview': None, 'state': state}
        raw = raw_text if raw_text is not None else target.get('raw_text', '')
        if not raw:
            raise ValueError('原始粘贴内容为空，无法回填。')
        before_task = _block_snapshot(target, multi=True)
    else:
        target = working
        if not raw:
            raise ValueError('原始粘贴内容为空，无法回填。')
        before_task = _block_snapshot(working)

    try:
        if multi:
            parsed_batch = parse_tasks(raw, source_name=source_name, tokens=tokens,
                                       rules=rules)
            if len(parsed_batch['tasks']) != 1:
                raise ValueError('回填要求单条原始记录，实际解析到 %d 条。'
                                 % len(parsed_batch['tasks']))
            parsed = parsed_batch['tasks'][0]
        else:
            parsed = parse_core(raw, source_name=source_name, tokens=tokens, rules=rules)

        changed = _apply_blocks(target, parsed, blocks=blocks, only_empty=only_empty,
                                protected=protected, tokens=tokens, rules=rules)

        target['raw_text'] = raw
        target['rules'] = target.get('rules') or {}
        if tokens is not None:
            target['rules']['role_tokens'] = copy.deepcopy(tokens)
            target['last_valid_rules'] = copy.deepcopy(target['rules'])
        if rules is not None:
            target['rules']['source_pick'] = copy.deepcopy(rules)
            target['last_valid_rules'] = copy.deepcopy(target['rules'])
        if multi:
            working['active_task_id'] = target.get('r2v_uid') or target.get('task_id')

        after = _block_snapshot(target, multi=multi)
        result = {
            'ok': True,
            'changed': sorted(set(changed)),
            'before': preview_task(before_task) if multi else preview_core(before_task),
            'after': preview_task(after) if multi else preview_core(after),
            'anomalies': copy.deepcopy(target['last_anomalies']),
            'state': working,
        }
    except Exception as exc:
        state.setdefault('refill_errors', []).append(str(exc))
        return {
            'ok': False, 'error': str(exc), 'changed': [],
            'preview': preview_task(before_task) if multi else preview_core(before_task),
            'state': state,
        }

    # 只替换目标任务的引用；其他任务保持原对象，绝不串行。
    if multi:
        # 按内容身份映射回原顺序：只有目标任务被替换，其他任务对象保持原值。
        updated = {t.get('r2v_uid') or t.get('task_id'): t for t in working['tasks']}
        working['tasks'] = [updated.get(t.get('r2v_uid') or t.get('task_id'), t)
                            for t in state['tasks']]
    state.clear()
    state.update(working)
    return result


def save_rule(state, name, value):
    """保存规则草稿（需显式发布才成为共享模板）。"""
    state.setdefault('draft_rules', {})[name] = copy.deepcopy(value)
    return state['draft_rules'][name]
