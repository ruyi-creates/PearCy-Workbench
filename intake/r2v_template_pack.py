"""R2V 规则模板包（规格 §8）。

一套模板包适配多个来源版式，只含规则，不含样本数据、业务 URL、人员信息、
本机绝对路径。导出为 JSON 文件由同事导入，不依赖账号和服务器。
"""
import json
import re

from .r2v_core import DEFAULT_ROLE_TOKENS, SECTION_TITLES

PACK_VERSION = 1
_FORBIDDEN_KEY = re.compile(r'https?://|/Users/|[A-Za-z]:\\', re.I)


def new_pack(name, project='r2v'):
    if project != 'r2v':
        raise ValueError('规则模板包当前只支持 R2V；T2V 样本未提供，不得套用。')
    if not str(name or '').strip():
        raise ValueError('模板包名称不能为空')
    return {
        'format': 'r2v-rule-pack',
        'pack_version': PACK_VERSION,
        'name': str(name).strip(),
        'project': 'r2v',
        'version': 1,
        'rules': {
            'role_tokens': {k: list(v) for k, v in DEFAULT_ROLE_TOKENS.items()},
            'section_titles': list(SECTION_TITLES),
            'manuscript_order': 'left-machine-right-annotated',
            'layouts': [],  # 已确认的来源版式特征
            'optional_columns': [],  # 默认关闭
        },
        'output_prefs': {},
    }


def add_layout(pack, layout_id, signature, note=''):
    """登记一个已确认的来源版式；signature 只含结构特征，不含原值。"""
    if pack.get('format') != 'r2v-rule-pack':
        raise ValueError('不是 R2V 规则模板包')
    clean = {k: signature.get(k) for k in ('columns', 'url_cols', 'count_cols')
             if signature.get(k) is not None}
    if not clean:
        raise ValueError('版式签名为空')
    layouts = pack['rules'].setdefault('layouts', [])
    if any(item.get('id') == layout_id for item in layouts):
        raise ValueError('版式 ID 已存在：%s' % layout_id)
    layouts.append({'id': str(layout_id), 'signature': clean, 'note': str(note or '')})
    return pack


def set_optional_columns(pack, columns):
    """可选附带列默认关闭；仅显式调用才加入。"""
    if not isinstance(columns, list):
        raise ValueError('附带列必须是列号数组')
    pack['rules']['optional_columns'] = [int(c) for c in columns]
    return pack


def validate(pack):
    """校验模板包：只含规则，禁止业务数据与绝对路径。"""
    if not isinstance(pack, dict):
        raise ValueError('模板包格式无效')
    if pack.get('format') != 'r2v-rule-pack':
        raise ValueError('不是 R2V 规则模板包')
    if pack.get('project') != 'r2v':
        raise ValueError('模板包项目必须为 r2v')
    rules = pack.get('rules')
    if not isinstance(rules, dict):
        raise ValueError('模板包缺少 rules')
    if not isinstance(rules.get('role_tokens'), dict):
        raise ValueError('模板包缺少素材识别规则')
    if rules.get('manuscript_order') != 'left-machine-right-annotated':
        raise ValueError('文稿顺序规则无效')
    serialized = json.dumps(pack, ensure_ascii=False)
    if _FORBIDDEN_KEY.search(serialized):
        raise ValueError('模板包含业务 URL 或本机绝对路径，禁止分享')
    return True


def export_pack(pack):
    """导出为字符串。草稿与发布分离：调用方确认后才导出。"""
    validate(pack)
    return json.dumps(pack, ensure_ascii=False, indent=2)


def import_pack(payload):
    """从字符串/字典导入，返回校验后的模板包。"""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            raise ValueError('模板包 JSON 无法解析')
    validate(payload)
    return payload


def merge_pack(existing, incoming, strategy='new-version'):
    """同名模板不得静默覆盖：显式选择 new-version 或 replace。"""
    if incoming.get('name') != existing.get('name'):
        raise ValueError('模板名不同，不能合并')
    if strategy == 'replace':
        return incoming
    if strategy == 'new-version':
        result = json.loads(json.dumps(incoming))
        result['version'] = int(existing.get('version', 1)) + 1
        return result
    raise ValueError('请选择新建版本或替换')
