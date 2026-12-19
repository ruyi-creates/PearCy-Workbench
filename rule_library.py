"""§8 规则库：用户自定义检查规则，只提示不改稿（规格 §8.1-8.3）。

设计要点：
- 每条规则含：名称/原文/正例/错例/匹配方式/提示级别/文字色底色/生效范围/启用/动作；
- 生效范围（§8.3）：项目(R2V/T2V) × 工作稿(机标/人标/质检) × 字段(六栏任一) × 可选模板；
- 库存固定数据目录 JSON，不写死绝对路径，可导入导出，不落业务 URL/样本/人名/本机路径；
- 动作本期恒为「只高亮」：规则只改屏幕显示，不进真实文稿 runs，不进复制结果（§8.4）。
"""
import json
import re
import time

from client_paths import data_dir

STORE = 'rule_library.json'
BUILTIN_STORE = 'rule_builtin.json'
FIELDS = ('基调', '场景', '主体', '画面元素', '总结', '自然指令')
PROJECTS = ('r2v', 't2v')
DOCS = ('machine', 'annotated', 'quality')
LEVELS = ('info', 'warn', 'error')
COLORS = ('black', 'gray', 'red', 'orange', 'yellow', 'green', 'blue', 'purple')
MATCH_MODES = ('keyword', 'regex')
ACTIONS = ('highlight',)

_FIELDS = {
    'name': str, 'pattern': str, 'example_ok': str, 'example_bad': str,
    'match': str, 'level': str, 'ink': str, 'highlight': str,
    'action': str, 'project': str, 'docs': list, 'fields': list,
    'enabled': bool,
}
_REQUIRED = ('name', 'pattern')


def _path():
    return data_dir() / STORE


def _read_strict():
    path = _path()
    if not path.exists():
        return {'version': 1, 'rules': []}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError('规则库文件已损坏：%s。请修复或删除后重试。' % exc) from None
    if not isinstance(data, dict) or not isinstance(data.get('rules'), list):
        raise ValueError('规则库文件格式不正确，拒绝写入以免冲掉其余规则。')
    return data


def _write(data):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    temporary.replace(path)


def validate_rule(record, rule_id=None):
    """校验并补全单条规则；返回干净 dict，非法字段抛 ValueError。"""
    if not isinstance(record, dict):
        raise ValueError('规则必须是对象')
    name = str(record.get('name') or '').strip()
    pattern = str(record.get('pattern') or '')
    if not name:
        raise ValueError('规则名称不能为空')
    if not pattern:
        raise ValueError('规则匹配内容不能为空')
    match = record.get('match') or 'keyword'
    if match not in MATCH_MODES:
        raise ValueError('未知匹配方式：%s' % match)
    if match == 'regex':
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError('正则表达式无效：%s' % exc) from None
    level = record.get('level') or 'warn'
    if level not in LEVELS:
        raise ValueError('未知提示级别：%s' % level)
    ink = record.get('ink') or 'red'
    highlight = record.get('highlight') or 'yellow'
    if ink not in COLORS or highlight not in COLORS:
        raise ValueError('未知颜色标记')
    docs = [d for d in (record.get('docs') or []) if d in DOCS] or ['quality']
    raw_fields = record.get('fields')
    if raw_fields is None:
        fields = list(FIELDS)
    else:
        fields = []
        for f in raw_fields:
            if f not in FIELDS:
                raise ValueError('未知生效字段：%s' % f)
            fields.append(f)
        if not fields:
            raise ValueError('生效字段不能为空')
    project = record.get('project') or 't2v'
    if project not in PROJECTS:
        raise ValueError('未知项目：%s' % project)
    action = record.get('action') or 'highlight'
    if action not in ACTIONS:
        raise ValueError('未知动作：%s' % action)
    enabled = record.get('enabled')
    return {
        'id': rule_id or ('rule-%d' % int(time.time() * 1000)),
        'name': name,
        'pattern': pattern,
        'match': match,
        'example_ok': str(record.get('example_ok') or ''),
        'example_bad': str(record.get('example_bad') or ''),
        'level': level,
        'ink': ink,
        'highlight': highlight,
        'project': project,
        'docs': docs,
        'fields': fields,
        'template': str(record.get('template') or ''),
        'enabled': True if enabled is None else bool(enabled),
        'action': action,
        'updated': int(time.time()),
    }


def list_rules(project=None):
    """返回规则列表；project 给定时只返回该项目规则。"""
    data = _read_strict()
    rules = data.get('rules') or []
    if project:
        rules = [r for r in rules if r.get('project') == project]
    return rules


def save_rule(record, rule_id=None):
    """新增或更新一条规则；rule_id 给定时覆盖，否则新增。返回保存后的规则。"""
    data = _read_strict()
    rules = data.get('rules') or []
    target = None
    if rule_id:
        for index, existing in enumerate(rules):
            if existing.get('id') == rule_id:
                target = index
                break
        if target is None:
            raise ValueError('规则不存在：%s' % rule_id)
    clean = validate_rule(record, rule_id)
    if target is None:
        rules.append(clean)
    else:
        rules[target] = clean
    data['rules'] = rules
    _write(data)
    return clean


def delete_rule(rule_id):
    data = _read_strict()
    rules = data.get('rules') or []
    kept = [r for r in rules if r.get('id') != rule_id]
    if len(kept) == len(rules):
        raise ValueError('规则不存在：%s' % rule_id)
    data['rules'] = kept
    _write(data)


def set_enabled(rule_id, enabled):
    data = _read_strict()
    for rule in data.get('rules') or []:
        if rule.get('id') == rule_id:
            rule['enabled'] = bool(enabled)
            rule['updated'] = int(time.time())
            _write(data)
            return rule
    raise ValueError('规则不存在：%s' % rule_id)


def toggle_batch(rule_ids, enabled):
    """批量启停：逐条改，遇未知 ID 收集但不中断（幂等）。"""
    data = _read_strict()
    wanted = set(rule_ids or [])
    hit = 0
    for rule in data.get('rules') or []:
        if rule.get('id') in wanted:
            rule['enabled'] = bool(enabled)
            rule['updated'] = int(time.time())
            hit += 1
    _write(data)
    return hit


def restore_defaults():
    """恢复默认：清空用户自定义规则并复位内置规则启停（内置规则不落用户库）。
    返回恢复结果，前端据此重绘。用户作业数据完全不动。"""
    data = _read_strict()
    removed = len(data.get('rules') or [])
    data['rules'] = []
    data['version'] = 2
    _write(data)
    _write_builtin({'disabled': []})
    return {'ok': True, 'removed': removed, 'builtin_kept': True,
            'builtin_disabled': []}


# ---------------- 内置规则的逐条启停（与自定义规则同一入口） ----------------

def _builtin_path():
    return data_dir() / BUILTIN_STORE


def _read_builtin():
    path = _builtin_path()
    if not path.exists():
        return {'disabled': []}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'disabled': []}
    if not isinstance(data, dict) or not isinstance(data.get('disabled'), list):
        return {'disabled': []}
    return data


def _write_builtin(data):
    path = _builtin_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    temporary.replace(path)


def disabled_builtin():
    """返回被用户停用的内置规则 ID 列表。"""
    return [str(item) for item in (_read_builtin().get('disabled') or [])]


def set_builtin_enabled(rule_id, enabled):
    """逐条启停内置规则；停用状态落库，重启后仍生效。"""
    rule_id = str(rule_id or '').strip()
    if not rule_id:
        raise ValueError('内置规则 ID 不能为空')
    data = _read_builtin()
    disabled = set(str(item) for item in (data.get('disabled') or []))
    if enabled:
        disabled.discard(rule_id)
    else:
        disabled.add(rule_id)
    data['disabled'] = sorted(disabled)
    _write_builtin(data)
    return {'id': rule_id, 'enabled': bool(enabled)}


def migrate():
    """旧配置平滑迁移：补 enabled / project / docs / fields / template 默认值。
    不删除任何用户规则，只补缺失键，保证升级后行为与前版一致。"""
    data = _read_strict()
    changed = 0
    for rule in data.get('rules') or []:
        if 'enabled' not in rule:
            rule['enabled'] = True
            changed += 1
        if 'project' not in rule:
            rule['project'] = 't2v'
            changed += 1
        if 'docs' not in rule:
            rule['docs'] = ['quality']
            changed += 1
        if 'fields' not in rule:
            rule['fields'] = list(FIELDS)
            changed += 1
        if 'template' not in rule:
            rule['template'] = ''
            changed += 1
    if changed:
        _write(data)
    return {'migrated': changed, 'total': len(data.get('rules') or [])}


def export_rules():
    """导出规则包：不含业务 URL、样本正文、人名、本机绝对路径（§8.6/§13.5）。

    示例字段只保留结构示意，不保留用户粘贴的真实内容。
    """
    data = _read_strict()
    rules = data.get('rules') or []
    clean = []
    for rule in rules:
        clean.append({
            'id': rule.get('id'), 'name': rule.get('name'),
            'pattern': rule.get('pattern'), 'match': rule.get('match'),
            'example_ok': '', 'example_bad': '',
            'level': rule.get('level'), 'ink': rule.get('ink'),
            'highlight': rule.get('highlight'), 'project': rule.get('project'),
            'docs': rule.get('docs'), 'fields': rule.get('fields'),
            'enabled': rule.get('enabled'), 'action': rule.get('action'),
        })
    return {'format': 'r2v-highlight-rule-pack', 'version': 1, 'rules': clean}


def import_rules(payload, replace=False):
    """导入规则包。replace=True 覆盖同名（按 id），否则同名新建版本（§8.6）。

    两种模式都从现有规则库出发：replace=True 覆盖匹配 ID 的规则，
    replace=False 遇同名时新建版本（加"（导入）"后缀，生成新 ID）。
    """
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            raise ValueError('规则包不是合法 JSON') from None
    if not isinstance(payload, dict) or payload.get('format') != 'r2v-highlight-rule-pack':
        raise ValueError('不是规则包文件（缺 format: r2v-highlight-rule-pack）')
    incoming = payload.get('rules') or []
    if not isinstance(incoming, list):
        raise ValueError('规则包 rules 必须是列表')
    data = _read_strict()
    rules = list(data.get('rules') or [])
    added = replaced = 0
    for record in incoming:
        try:
            clean = validate_rule(record, record.get('id'))
        except ValueError:
            continue
        existing_index = next((i for i, r in enumerate(rules)
                               if r.get('id') == clean['id']), None)
        if existing_index is not None:
            if replace:
                rules[existing_index] = clean
                replaced += 1
            else:
                clean['id'] = 'rule-%d' % int(time.time() * 1000)
                clean['name'] = clean['name'] + '（导入）'
                rules.append(clean)
                added += 1
        else:
            rules.append(clean)
            added += 1
    data['rules'] = rules
    _write(data)
    return {'added': added, 'replaced': replaced, 'total': len(rules)}
