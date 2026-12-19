"""PearCy 4.9.0 统一诊断基础：章节解析、字面保护区、编号解析、码点偏移。

所有偏移均为 Python Unicode 码点下标，相对于「单个字段的纯文本」。
前端负责把码点偏移转成 JS UTF-16 偏移，再映射到富文本 DOM Range。
本模块只做纯文本分析，不读写文件、不联网、不修改任何稿件。
"""
import re

T2V_FIELDS = ('基调', '场景', '主体', '画面元素', '总结', '自然指令')
REF_FIELDS = ('任务类型', '提示', '参考关系标签', '视觉标签', '听觉标签', '输入描述')
ALL_FIELDS = REF_FIELDS + T2V_FIELDS

# 编号类型：与工具台 tag-catalog / 素材 role 对齐
NUMBER_TYPES = ('主体', '场景', '图片', '视频', '音频', '造型', '字幕')
NUMBER_RE = re.compile(r'<([^<>\s]*?)>')
NUMBER_TOKEN_RE = re.compile(r'^(主体|场景|图片|视频|音频|造型|字幕)(\d+)$')
SECTION_RE = re.compile(r'^##\s*([^\n#]+)\n?', re.M)
# 尖括号内是编号但夹了空格的候选：NUMBER_RE 因禁止空白而无法识别，单独探测。
SPACED_TOKEN_RE = re.compile(r'^\s*(主体|场景|图片|视频|音频|造型|字幕)\s*(\d+)\s*$')
TIME_TOKEN_RE = re.compile(r'第\s*(\d+(?:\.\d+)?)\s*秒')
RANGE_RE = re.compile(r'(?:^|\n)\s*(\d+(?:\.\d+)?)\s*[-–—~～至]\s*(\d+(?:\.\d+)?)\s*秒')
URL_RE = re.compile(r'https?://[^\s<>，。；）】}]+|(?:www\.)[^\s<>，。；）】}]+')

# 中文叙述中出现半角标点的候选（仅作格式建议，保护字面内容后判断）
HALF_PUNCT_RE = re.compile(r'[\u4e00-\u9fff][,;:!?](?=[\u4e00-\u9fff]|\s|$)')
DUP_PUNCT_RE = re.compile(r'([，。！？；、：])\1+')
INVISIBLE_RE = re.compile(r'[\u200b\u200c\u200d\ufeff\u2060]')
GROUP_WORDS = ('两人', '二人', '双方', '她们', '他们', '各人', '众人', '两人分别')


def codepoints(text):
    return list(str(text or ''))


def cp_len(text):
    return len(codepoints(text))


def sections(text):
    """把整篇文本解析成章节列表。

    返回 [{'name': str, 'start': int, 'end': int, 'body': str, 'raw': str}]，
    start/end 为正文（章节头之后）的码点区间。章节外的前言不归属任何章节。
    """
    src = str(text or '')
    found = []
    for match in SECTION_RE.finditer(src):
        name = match.group(1).strip()
        start = match.end()
        found.append({'name': name, 'start': start, 'end': len(src), 'body': '', 'raw': name})
    for index, item in enumerate(found):
        stop = found[index + 1]['start'] if index + 1 < len(found) else len(src)
        # 回溯到下一个 '## ' 之前，保留章节之间的空行在上一节正文内
        head = src.rfind('## ', item['start'], stop)
        if head >= 0:
            stop = head
        item['end'] = stop
        item['body'] = src[item['start']:stop]
    return found


def section_map(text):
    result = {}
    for item in sections(text):
        result.setdefault(item['name'], []).append(item)
    return result


def literal_spans(text):
    """返回字面保护区间 [(start, end, kind)]（码点）。

    台词 {}、字幕【】、音乐（）、显式音效 <>、网址、英文台词内部不做检查。
    <主体1> 这类规范编号不是音效字面，单独排除。
    """
    src = str(text or '')
    spans = []
    pairs = {'{': ('}', 'speech'), '【': ('】', 'caption'), '（': ('）', 'music')}
    stack = []
    for index, char in enumerate(src):
        if char in pairs:
            stack.append((index, pairs[char]))
        elif stack and char == stack[-1][1][0]:
            start, (_, kind) = stack.pop()
            spans.append((start, index + 1, kind))
    for match in NUMBER_TOKEN_RE.finditer(''):
        pass  # 保留占位，编号 token 由 number_spans 单独处理
    for match in URL_RE.finditer(src):
        spans.append((match.start(), match.end(), 'url'))
    # 显式音效 <...>：非规范编号的尖括号内容
    angle = re.compile(r'<([^<>\n]{1,60})>')
    for match in angle.finditer(src):
        if not NUMBER_TOKEN_RE.match(match.group(1)):
            spans.append((match.start(), match.end(), 'sound'))
    return sorted(spans)


def in_spans(offset, spans):
    return any(start <= offset < end
               for start, end, *_ in spans)


def overlaps_span(start, end, spans):
    return any(start < span_end and end > span_start
               for span_start, span_end, *_ in spans)


def number_spans(text):
    """解析全文编号，返回定义与引用。

    定义判定：编号后紧跟全角冒号（或半角冒号，半角记为格式问题）。
    返回 {'all': [...], 'definitions': [...], 'references': [...]}，
    每项 {'type','num','token','start','end','colon','colon_offset','full'}。
    """
    src = str(text or '')
    spans = literal_spans(src)
    result = {'all': [], 'definitions': [], 'references': []}
    for match in NUMBER_RE.finditer(src):
        if overlaps_span(match.start(), match.end(), spans):
            continue
        token = NUMBER_TOKEN_RE.match(match.group(1))
        if not token:
            continue
        after = src[match.end():match.end() + 1]
        item = {
            'type': token.group(1), 'num': int(token.group(2)),
            'token': match.group(0), 'start': match.start(), 'end': match.end(),
            'colon': after if after in (':', '：') else '',
            'colon_offset': match.end() if after in (':', '：') else None,
            'full': match.group(0) == '<%s%d>' % (token.group(1), int(token.group(2))),
            'raw_inside': match.group(1),
        }
        result['all'].append(item)
        if item['colon']:
            result['definitions'].append(item)
        else:
            result['references'].append(item)
    return result


def spaced_number_spans(text):
    """尖括号内是编号但夹了空格的候选（<主体 1> / <主体1 >）。

    NUMBER_RE 禁止尖括号内出现空白，这类写法会被当作音效字面而静默漏检。
    这里单独识别，交给格式检查提示「去掉编号内空格」。
    台词 {}、字幕【】内部的字面保持原样，不提示。
    """
    src = str(text or '')
    literal = [(start, end) for start, end, kind in literal_spans(src)
               if kind in ('speech', 'caption')]
    found = []
    for match in re.finditer(r'<([^<>\n]{1,40})>', src):
        inside = match.group(1)
        token = SPACED_TOKEN_RE.match(inside)
        if not token:
            continue
        if any(start <= match.start() < end for start, end in literal):
            continue
        canonical = '%s%d' % (token.group(1), int(token.group(2)))
        if inside != canonical:
            found.append({'type': token.group(1), 'num': int(token.group(2)),
                          'token': match.group(0), 'start': match.start(),
                          'end': match.end(), 'raw_inside': inside})
    return found


def definition_entries(text, field):
    """输入描述 / 主体等「一行一个定义」的条目解析。

    返回 [{'num': int|None, 'type': str|None, 'content': str,
           'content_start': int, 'content_end': int, 'line_start': int, 'line_end': int}]。
    content 已去掉定义前缀和条目分隔换行。
    """
    src = str(text or '')
    entries = []
    pos = 0
    for line in src.split('\n'):
        line_start = pos
        line_end = pos + len(line)
        pos = line_end + 1
        stripped = line.strip()
        if not stripped:
            continue
        match = re.match(r'^<\s*([^<>\s]*?)\s*>\s*[：:]\s*', line)
        num = None
        kind = None
        content = stripped
        content_start = line_start + (len(line) - len(line.lstrip()))
        if match:
            token = NUMBER_TOKEN_RE.match(match.group(1))
            if token:
                kind, num = token.group(1), int(token.group(2))
            content = line[match.end():]
            content_start = line_start + match.end()
        content = content.rstrip()
        content_end = content_start + len(content)
        entries.append({'num': num, 'type': kind, 'content': content,
                        'content_start': content_start, 'content_end': content_end,
                        'line_start': line_start, 'line_end': line_end})
    return entries


def parse_duration(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def field_texts(fields):
    """规格化字段输入：值为 str 或 list(runs) 均可。"""
    result = {}
    for key, value in (fields or {}).items():
        if isinstance(value, str):
            result[key] = value
        elif isinstance(value, list):
            result[key] = ''.join(str(run.get('text', '')) for run in value if isinstance(run, dict))
        else:
            result[key] = str(value or '')
    return result
