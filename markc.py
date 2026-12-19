"""从 T2V 整行粘贴中抽取六列标注原稿，作为质检稿的初始来源。"""

SECTIONS = ('基调', '场景', '主体', '画面元素', '总结', '自然指令')
MAX_SECTION_CHARS = 100_000
MAX_TOTAL_CHARS = 1_000_000
_COLUMN_START = {'F': 5, 'H': 7}


def column_start(layout):
    """返回六栏在粘贴行里的零基起始索引；非 T2V 返回 None。"""
    if not layout or layout.get('key') not in ('tv2', 't2av'):
        return None
    letter = layout.get('output_start', 'H')
    return _COLUMN_START.get(letter, 5 if layout.get('key') == 't2av' else 7)


def extract(row, layout):
    """从一行粘贴里抽出标C 六栏；六列全空返回 None（页栏空着）。

    表头行由调用方跳过；只按固定列或语义列取值，绝不向后猜列归属。
    T2V 语义表头用 semantic.v2_* 映射，不依赖固定列位。
    """
    if not isinstance(row, (list, tuple)):
        return None
    if layout and layout.get('key') == 't2v_semantic':
        semantic = layout.get('semantic', {})
        from . import t2v_semantic
        sections = {}
        for name in SECTIONS:
            field = next((key for key, label in t2v_semantic.SECTION_NAMES.items()
                          if label == name), None)
            index = semantic.get(field) if field else None
            sections[name] = (row[index] if index is not None and index < len(row)
                              and isinstance(row[index], str) else '')
        return validate(sections) if has_content(sections) else None
    start = column_start(layout)
    if start is None:
        return None
    cells = row[start:start + len(SECTIONS)]
    if len(cells) < len(SECTIONS):
        return None
    sections = {name: (cell if isinstance(cell, str) else '')
                for name, cell in zip(SECTIONS, cells)}
    if not has_content(sections):
        return None
    return validate(sections)


def validate(sections):
    """只保留六个固定键，逐字保留内容；多余键丢弃，超长拒绝。"""
    if not isinstance(sections, dict):
        return None
    cleaned = {}
    for name in SECTIONS:
        value = sections.get(name, '')
        cleaned[name] = value if isinstance(value, str) else ''
    if sum(len(v) for v in cleaned.values()) > MAX_TOTAL_CHARS:
        raise ValueError('标C 内容过长，已拒绝导入')
    for name, value in cleaned.items():
        if len(value) > MAX_SECTION_CHARS:
            raise ValueError('标C 的「%s」栏过长，已拒绝导入' % name)
    return cleaned


def has_content(sections):
    """是否有内容；仅用于判断空页与是否拦截 AI，不构成模式分流。"""
    return isinstance(sections, dict) and any(
        isinstance(v, str) and v.strip() for v in sections.values())


def shared_sections(mark_c, saved):
    """兼容旧版保存位置，为该行的默认工作稿提供初始内容。

    优先级：已保存的人工稿 > 原始标C > None（前端回退到机标预填）。
    已保存稿即使六栏全空也算有效，否则用户清空后会被标C 重新灌回去。
    """
    if isinstance(saved, dict):
        return validate(saved)
    if has_content(mark_c):
        return validate(mark_c)
    return None


def preview(sections):
    """只读页栏展示文本，六章恒定顺序；无内容返回空串，页栏保持空着。"""
    if not has_content(sections):
        return ''
    values = validate(sections) or {name: '' for name in SECTIONS}
    return '\n\n'.join('## %s\n%s' % (name, values[name]) for name in SECTIONS)
