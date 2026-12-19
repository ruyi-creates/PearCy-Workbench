"""T2V 六栏富文本：飞书文档 / 飞书表格两套剪贴板内容生成器。

颜色真值来源（不是近似值）：Lark.app 内置 CSS 变量
    --ccmtoken-doc-textcolor-{callout-gray,gray,red,orange,yellow,green,blue,purple}
位于 Lark Framework.framework/.../webcontent/space.asar。编辑器显示、SQLite/JSON
持久化与剪贴板 HTML 全部复用同一组 HEX，因此「平台内看到的颜色」与「粘到
飞书后的颜色」逐字节相同。

飞书有两个互不兼容的粘贴目标，各自只认一种 HTML 形态：

* 文档（Docs）  -> 扁平 HTML 片段：``<meta charset>`` 开头，不能出现 <table>。
  表格包装会让文档走「插入表格」分支并丢掉行内字色。
* 表格（Sheet / Excel）-> 完整 HTML 表格：``<table><tr><td data-sheet-value=...>``。
  单元格富文本描述放在 td 的 data-sheet-value JSON 里，td 内的每个 span 再带
  精确色值；缺 charset 时中文会乱码、飞书会退回读纯文本 TSV 而丢掉全部颜色。

一次复制只能有一种 public.html，所以按目标选择形态；剪贴板其余 flavor 一致。
刻意不写 public.rtf：飞书不读它，而 macOS 的 NSAttributedString 会把 RTF
色表当 calibrated RGB 再换算一次（#1F2329 会被读成 #292F36），多一个通道就
多一处偏色。

字号：飞书表格/文档的标准字号是 10 号。旧版 td 写死 11 号字，粘过去比周围单元格
大一号。现在字号与颜色一样只有一个真值 PASTE_FONT_SIZE_PT：文档片段、表格
td、每个 span 三处都写 10pt。data-sheet-value 的 run JSON 刻意**不**写字号
字段——它由飞书按单元格默认值（10 号）补全，写未知字段反而有 pt/px 单位歧义。
"""
from html import escape
import json
import re

from .parser import TV2_SECTIONS, encode_tsv_row

# 飞书文档「文字颜色」工具栏的 8 个标准色。保留 black/yellow/green/red 四个
# 历史键名，旧批次保存的颜色名仍然可读，只是现在显示为飞书原生色值。
FEISHU_DOC_COLORS = {
    'black': '#1F2329',   # 默认正文色（callout-gray）
    'gray': '#8F959E',
    'red': '#D83931',
    'orange': '#DE7802',
    'yellow': '#DC9B04',
    'green': '#2EA121',
    'blue': '#245BDB',
    'purple': '#6425D0',
}
COLORS = FEISHU_DOC_COLORS

# 飞书表格/文档的标准字号（pt）。剪贴板所有形态共用，禁止在别处硬编码。
PASTE_FONT_SIZE_PT = 10
FONT_SIZE_CSS = 'font-size:%dpt' % PASTE_FONT_SIZE_PT


def color_hex(color):
    """Return an uppercase #RRGGBB for a named Feishu color or a literal HEX."""
    if not isinstance(color, str):
        return None
    return COLORS.get(color) or (color.upper() if re.fullmatch(r'#[0-9a-fA-F]{6}', color) else None)


def _rgb(hex_color):
    """Convert #RRGGBB to an (r, g, b) tuple for rgb() CSS declarations."""
    value = color_hex(hex_color)
    return tuple(int(value[index:index + 2], 16) for index in (1, 3, 5))


def plain_runs(sections):
    """旧批次没有颜色记录时，全部按飞书默认正文色读取。"""
    return {
        name: ([{'text': sections.get(name, ''), 'color': 'black'}]
               if sections.get(name, '') else [])
        for name in TV2_SECTIONS
    }


def validate_runs(sections, runs):
    """校验并合并相邻同色片段；片段拼接必须与六栏纯文本逐字一致。"""
    if not isinstance(runs, dict):
        raise ValueError('文字颜色记录格式无效')
    cleaned = {}
    for name in TV2_SECTIONS:
        source = runs.get(name, [])
        if not isinstance(source, list) or len(source) > 100_000:
            raise ValueError('文字颜色片段数量无效')
        result = []
        for run in source:
            if not isinstance(run, dict):
                raise ValueError('文字颜色片段格式无效')
            text = run.get('text')
            color = run.get('color')
            if not isinstance(text, str) or not color_hex(color):
                raise ValueError('文字颜色片段内容无效')
            if not text:
                continue
            if result and result[-1]['color'] == color:
                result[-1] = {'text': result[-1]['text'] + text, 'color': color}
            else:
                result.append({'text': text, 'color': color})
        if ''.join(run['text'] for run in result) != sections.get(name, ''):
            raise ValueError('文字颜色与六栏内容不同步，请重新编辑后再保存')
        cleaned[name] = result
    return cleaned


def colored_span(run):
    """Render one run with the same RGB triplet in three equivalent notations.

    Lark's paste parser reads CSS ``color:``, Chromium/WebKit also accepts
    ``rgb()``, and legacy ``<font color>`` covers table importers that strip
    inline style. All three encode the exact same Feishu palette value.
    ``font-size`` is attached to every span as well, so a paste parser that
    reads runs instead of the container still gets the standard 10pt.
    """
    value = color_hex(run['color'])
    red, green, blue = _rgb(value)
    text = escape(run['text'], quote=False).replace('\n', '<br>')
    return ('<span style="color:%s;color:rgb(%d, %d, %d);%s">'
            '<font color="%s">%s</font></span>'
            % (value, red, green, blue, FONT_SIZE_CSS, value, text))


def sheet_value(runs):
    """Build the cell rich-text JSON Lark reads from ``data-sheet-value``.

    The text-run schema observed in Lark's renderer is ``{type, text, ...}``.
    Both ``fontColor`` (Lark's inline-style enum) and ``foreColor`` (older
    cell-serializer spelling) are written so either paste parser finds the
    color; unknown keys are ignored by Lark.
    """
    payload = []
    for run in runs:
        value = color_hex(run['color'])
        payload.append({
            'type': 'text',
            'text': run['text'],
            'fontColor': value,
            'style': {'fontColor': value, 'foreColor': value},
        })
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))


def build_sheet_html(sections, runs, fields=None):
    """Build a full HTML table for Feishu Sheets / pasted Excel cells.

    Args:
        sections: Mapping of the six T2V field names to their plain text.
        runs: Mapping of field names to ``[{'text': str, 'color': str}]``.
        fields: Optional iterable of field names; defaults to all six columns.

    Returns:
        A complete ``<html>`` document with a charset meta and one ``<td>`` per
        field. Each td carries ``data-sheet-value`` plus per-run colored spans.

    Raises:
        ValueError: If runs do not match the section text (via validate_runs).
    """
    checked = validate_runs(sections, runs)
    names = tuple(fields) if fields is not None else tuple(TV2_SECTIONS)
    cells = []
    for name in names:
        value = escape(sheet_value(checked[name]), quote=True)
        body = ''.join(colored_span(run) for run in checked[name])
        cells.append(
            '<td data-sheet-value="%s" style="mso-data-placement:same-cell;'
            'white-space:pre-wrap;font-family:Arial,sans-serif;%s;'
            'vertical-align:top">%s</td>' % (value, FONT_SIZE_CSS, body))
    return ('<html><head><meta charset="utf-8"></head><body>'
            '<table style="border-collapse:collapse"><tr>' + ''.join(cells) +
            '</tr></table></body></html>')


def build_tv2_rich_html(sections, runs, field=None):
    """Backward-compatible entry point: one row of six (or one) rich cells."""
    return build_sheet_html(sections, runs, (field,) if field is not None else None)


def build_document_html(runs):
    """Build a Feishu-shaped HTML fragment with one colored span per run.

    Lark writes ``<meta charset='utf-8'>`` followed by a bare fragment (no
    <html>/<body>/<table>) to the pasteboard. A <table> wrapper makes Docs take
    the table-paste branch and drop inline colors, so document copies must stay
    flat.
    """
    parts = ["<meta charset='utf-8'>"]
    parts.extend(colored_span(run) for run in runs)
    return ''.join(parts)


def build_document_clipboard(sections, runs, field):
    """Provide one field as plain text plus a Feishu Docs HTML fragment.

    Args:
        sections: Mapping of the six T2V field names to their plain text.
        runs: Mapping of field names to ``[{'text': str, 'color': str}]``.
        field: The single field being copied.

    Returns:
        A ``(plain_text, html_fragment)`` tuple. ``plain_text`` is the raw field
        text (not TSV-quoted) so a plain-text paste into a document is clean.

    Raises:
        ValueError: If the field is unknown or runs do not match the text.
    """
    if not isinstance(field, str) or field not in TV2_SECTIONS:
        raise ValueError('复制字段无效')
    checked = validate_runs(sections, runs)[field]
    text = sections.get(field, '') or ''
    return text, build_document_html(checked)


def build_tv2_document_clipboard(sections, runs):
    """Provide all six T2V sections as a flat Feishu Docs rich-text fragment.

    When the user switches the toolbar target to ``粘贴到：文档`` and clicks the
    main copy button, emitting a ``<table>`` makes Feishu Docs strip inline
    colors. Joining the six sections into a single flat run stream preserves
    every color across all six columns.
    """
    checked = validate_runs(sections, runs)
    flat_runs = []
    plain_parts = []
    for index, name in enumerate(TV2_SECTIONS):
        heading = ('\n\n' if index else '') + '## ' + name + '\n'
        flat_runs.append({'text': heading, 'color': 'black'})
        section_runs = checked[name]
        if section_runs:
            flat_runs.extend(section_runs)
        plain_parts.append('## ' + name + '\n' + (sections.get(name, '') or ''))
    return '\n\n'.join(plain_parts), build_document_html(flat_runs)


def build_sheet_clipboard(sections, runs, field):
    """Provide one field for a Feishu Sheet cell: plain text + table HTML.

    Unlike ``build_cell_clipboard`` this returns raw text (no TSV quoting), so
    a Sheet that falls back to ``text/plain`` still pastes one clean cell value
    while ``text/html`` carries the per-run Feishu colors.

    Args:
        sections: Mapping of the six T2V field names to their plain text.
        runs: Mapping of field names to ``[{'text': str, 'color': str}]``.
        field: The single field being copied.

    Returns:
        A ``(plain_text, table_html)`` tuple.

    Raises:
        ValueError: If the field is unknown or runs do not match the text.
    """
    if not isinstance(field, str) or field not in TV2_SECTIONS:
        raise ValueError('复制字段无效')
    validate_runs(sections, runs)
    text = sections.get(field, '') or ''
    return text, build_sheet_html(sections, runs, (field,))


def build_cell_clipboard(sections, runs, field):
    """Legacy single-cell entry point: TSV text + one-cell rich table HTML."""
    if not isinstance(field, str) or field not in TV2_SECTIONS:
        raise ValueError('复制字段无效')
    return encode_tsv_row([sections.get(field, '')]), build_sheet_html(
        sections, runs, (field,))
