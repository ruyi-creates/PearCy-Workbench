"""PearCy 4.9.0 智能校对统一诊断引擎。

九项编辑辅助（编号/素材/字数/配对/格式/时间/跨字段/复制前检查/规则管理）
共用本模块产出的统一诊断结果。纯本地计算：不联网、不接模型、不改稿件。

诊断项结构（finding）：
    id, rule_id, field, start, end, level, reason, fix, evidence
    start/end 为 Python Unicode 码点偏移，前端负责换算成 UTF-16 Range。

分级：serious=确定结构错误；format=确定格式问题；review=待核对；info=关联定位。
规则冲突或证据不足时一律降为 review，不自动判错。
"""
import hashlib
import json
import re

from . import proof_base as base

VERSION = '4.9.0'
DEFAULT_LIMITS = {'input': 50, 'subject': 300}

# 内置规则：id 稳定，供 UI 逐条启停；自定义规则由 rule_library 单独存放。
BUILTIN_RULES = (
    ('PF-NUM-DUP', '编号重复定义', 'serious'),
    ('PF-NUM-UNDEF', '引用编号缺定义', 'serious'),
    ('PF-NUM-SKIP', '编号跳号', 'review'),
    ('PF-NUM-SPACE', '编号内多余空格', 'format'),
    ('PF-NUM-COLON', '定义使用半角冒号', 'format'),
    ('PF-NUM-UNUSED', '已定义编号未显式引用', 'review'),
    ('PF-ASSET-MISSING', '引用编号不在素材清单', 'review'),
    ('PF-ASSET-STATE', '素材文件状态异常', 'review'),
    ('PF-LEN-INPUT', '输入描述超出字数上限', 'format'),
    ('PF-LEN-SUBJECT', '主体定义超出字数上限', 'format'),
    ('PF-PAIR-OPEN', '成对符号缺少闭合', 'review'),
    ('PF-FMT-SECTION', '章节缺漏或顺序异常', 'format'),
    ('PF-FMT-EMPTY', '必填章节为空', 'format'),
    ('PF-FMT-CROWD', '多条定义挤在同一行', 'format'),
    ('PF-FMT-PUNCT', '重复标点或中文半角标点', 'format'),
    ('PF-FMT-TAG', '标签归栏异常', 'review'),
    ('PF-FMT-INVISIBLE', '存在不可见字符', 'review'),
    ('PF-FMT-LOOP', '长段文字循环重复', 'review'),
    ('PF-TIME-DUP', '时间戳重复', 'serious'),
    ('PF-TIME-REVERSE', '时间戳倒置', 'serious'),
    ('PF-TIME-RANGE', '时间段倒置', 'serious'),
    ('PF-TIME-OVERLAP', '时间段重叠或嵌套', 'serious'),
    ('PF-TIME-OVER', '时间段超出实测时长', 'review'),
    ('PF-TIME-SAMESECOND', '同一秒多个动作', 'review'),
    ('PF-TIME-PRECISION', '时间戳小数位超出设置', 'format'),
    ('PF-CROSS-FIELD', '跨字段编号或事实待核对', 'review'),
    ('PF-COPY-PREFLIGHT', '复制前复查发现问题', 'review'),
)

LEVEL_ORDER = {'serious': 0, 'format': 1, 'review': 2, 'info': 3}


def _finding(findings, rule_id, field, start, end, reason, level='review', fix=None, evidence=''):
    findings.append({
        'id': 'PF-%04d' % (len(findings) + 1),
        'rule_id': rule_id, 'field': field,
        'start': int(start), 'end': int(end),
        'level': level, 'reason': reason,
        'fix': fix or '', 'evidence': evidence or '',
    })


def _dedupe(findings):
    """同一原因只报一次；多处位置合并到 locations 供前端全部定位。"""
    merged = {}
    for item in findings:
        key = (item['rule_id'], item['field'], item['reason'])
        if key not in merged:
            clone = dict(item)
            clone['locations'] = [{'start': item['start'], 'end': item['end']}]
            merged[key] = clone
        else:
            target = merged[key]
            location = {'start': item['start'], 'end': item['end']}
            if location not in target['locations']:
                target['locations'].append(location)
    result = list(merged.values())
    result.sort(key=lambda item: (LEVEL_ORDER.get(item['level'], 9), item['field'], item['start']))
    for index, item in enumerate(result, 1):
        item['id'] = 'PF-%04d' % index
    return result


def doc_version(fields, task_id=''):
    payload = json.dumps({'task': task_id, 'fields': fields},
                         ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]


# ---------------- 1. 编号联动 ----------------

def check_numbers(fields, findings, scope='full'):
    """按章节解析定义与引用；字面编号（台词/字幕/音效/网址）不计入。"""
    full_text = '\n\n'.join('%s\n%s' % (name, text) for name, text in fields.items())
    parsed = base.number_spans(full_text)
    definitions = {}
    duplicates = []
    for item in parsed['definitions']:
        key = (item['type'], item['num'])
        if key in definitions:
            duplicates.append((definitions[key], item))
        else:
            definitions[key] = item

    # 全文按「字段名 + 换行 + 正文」拼接，offset_of 必须把字段名长度计入，
    # 否则全文偏移映射回字段时会错位、同因被拆到错误字段。
    offset_of = {}
    cursor = 0
    blocks = []
    for name, text in fields.items():
        block_start = cursor
        block = '%s\n%s' % (name, text)
        cursor += len(block)
        blocks.append((name, block_start + len(name) + 1, block_start + len(block)))
        offset_of[name] = (block_start + len(name) + 1, block_start + len(block))
        cursor += 2  # '\n\n'.join 的分隔

    def locate(item):
        for name, start, end in blocks:
            if start <= item['start'] < end:
                return name, max(0, item['start'] - start), max(0, item['end'] - start)
        return next(iter(fields), ''), 0, 1

    for first, second in duplicates:
        field, start, end = locate(second)
        _finding(findings, 'PF-NUM-DUP', field, start, end,
                 '<%s%d> 重复定义；正文引用将指向不明确。' % (second['type'], second['num']),
                 'serious', '合并为一条定义，其余改为引用。', first['token'])

    # 带空格的编号写法（<主体 1> / <主体1 >）不被 NUMBER_RE 识别，
    # 会被当成音效字面静默漏检；这里单独补报，只提示格式，不判结构错。
    for item in base.spaced_number_spans(full_text):
        field, start, end = locate(item)
        _finding(findings, 'PF-NUM-SPACE', field, start, end,
                 '编号尖括号内存在多余空格：%s。' % item['token'], 'format',
                 '去掉尖括号内空格，写成 <%s%d>。' % (item['type'], item['num']),
                 item['token'])

    has_definition_section = any(name in fields for name in ('场景', '主体', '输入描述'))
    # 群体简称豁免：正文任何一处出现「两人/双方/他们」等，就不逐条报未引用。
    all_text = '\n'.join(fields.values())
    group_in_document = any(word in all_text for word in base.GROUP_WORDS)
    for item in parsed['references']:
        key = (item['type'], item['num'])
        if key not in definitions:
            field, start, end = locate(item)
            if item['type'] in base.NUMBER_TYPES and not has_definition_section and scope == 'partial':
                _finding(findings, 'PF-NUM-UNDEF', field, start, end,
                         '局部稿未包含定义章节，%s 的定义范围不足，无法核对。' % item['token'],
                         'review', '补交对应定义章节后再核对，不据此判错。', item['token'])
            else:
                _finding(findings, 'PF-NUM-UNDEF', field, start, end,
                         '引用 %s 没有找到定义。' % item['token'], 'serious',
                         '补上定义或修正编号。', item['token'])

    # 跳号与未显式引用
    by_type = {}
    for (kind, num), item in definitions.items():
        by_type.setdefault(kind, []).append((num, item))
    referenced = {(item['type'], item['num']) for item in parsed['references']}
    for kind, items in by_type.items():
        nums = sorted(num for num, _ in items)
        for num, item in items:
            field, start, end = locate(item)
            if item['colon'] == ':':
                _finding(findings, 'PF-NUM-COLON', field, item['colon_offset'] - start,
                         item['colon_offset'] - start + 1,
                         '%s 使用半角冒号定义。' % item['token'], 'format',
                         '改为全角冒号「：」。', item['token'])
            body = fields.get(field, '')
            group_hit = group_in_document and kind == '主体'
            if (kind, num) not in referenced and not group_hit and \
                    kind in ('主体', '场景', '图片', '视频', '音频'):
                _finding(findings, 'PF-NUM-UNUSED', field, start, end,
                         '%s 已定义但正文未显式引用；群体简称或辅助视角可能合法。' % item['token'],
                         'review', '确认是否需要在正文显式引用；证据不足不改稿。', item['token'])
        for index in range(1, len(nums)):
            if nums[index] != nums[index - 1] + 1 and nums[index] != nums[index - 1]:
                num = nums[index]
                item = dict(by_type[kind])[num]
                field, start, end = locate(item)
                _finding(findings, 'PF-NUM-SKIP', field, start, end,
                         '%s 类编号从 %s 跳到 %s，请核对是否缺条目。' % (kind, nums[index - 1], num),
                         'review', '确认编号规则后再决定是否改号。', item['token'])
    return {'definitions': sorted((k, v) for k, v in definitions.items()),
            'references': parsed['references']}


# ---------------- 2. 素材关联 ----------------

ROLE_TO_TYPE = {'reference_image': '图片', 'reference_video': '视频',
                'reference_audio': '音频', 'image': '图片', 'video': '视频', 'audio': '音频'}
KNOWN_STATES = {'known', 'ready', 'ok', 'complete', 'downloaded'}


def check_assets(assets, fields, findings):
    """只用当前题真实清单；目标视频不参与；清单不完整时降级为待核对。"""
    catalog = {}
    complete = True
    for asset in assets or []:
        role = asset.get('role') or ''
        kind = ROLE_TO_TYPE.get(role)
        if not kind or role in ('target', 'target_video'):
            continue
        status = str(asset.get('status') or asset.get('status_code') or '').lower()
        if status and status not in KNOWN_STATES:
            complete = False
        if asset.get('ready') is False or status in ('missing', 'failed', 'downloading', 'queued'):
            complete = False
        catalog.setdefault(kind, {})[int(asset.get('index') or 0)] = {
            'status': status or ('ready' if asset.get('ready') else 'unknown'),
            'ready': bool(asset.get('ready')), 'label': asset.get('label') or asset.get('original_filename') or '',
        }
    declared_complete = bool((assets and not any(
        a.get('manifest') in ('incomplete', 'parsing') for a in assets)))
    result = {'catalog': catalog, 'complete': complete and declared_complete,
              'excluded': ['target', 'target_video']}
    for name, text in fields.items():
        parsed = base.number_spans(text)
        for item in parsed['all']:
            if item['type'] not in ('图片', '视频', '音频'):
                continue
            entry = catalog.get(item['type'], {}).get(item['num'])
            if not entry:
                reason = ('%s 不在当前题素材清单中。' % item['token']) if result['complete'] \
                    else ('%s 不在当前已知清单中；清单可能尚未完整解析，待核对。' % item['token'])
                _finding(findings, 'PF-ASSET-MISSING', name, item['start'], item['end'],
                         reason, 'review' if not result['complete'] else 'serious',
                         '清单确定后再判断编号是否存在；当前不自动改稿。', item['token'])
            elif entry['status'] in ('missing', 'failed', 'downloading', 'queued', 'unknown'):
                _finding(findings, 'PF-ASSET-STATE', name, item['start'], item['end'],
                         '%s 在清单中但文件状态为 %s。' % (item['token'], entry['status']),
                         'review', '说明文件状态，不据此改动稿件。', item['token'])
    return result


# ---------------- 3. 字数 ----------------

def check_lengths(fields, findings, limits=None):
    limits = dict(DEFAULT_LIMITS, **(limits or {}))
    result = {}
    for name, text in fields.items():
        if name not in ('输入描述', '主体'):
            continue
        limit = int(limits['input'] if name == '输入描述' else limits['subject'])
        counts = []
        for entry in base.definition_entries(text, name):
            count = base.cp_len(entry['content'])
            counts.append({'num': entry['num'], 'kind': entry['type'], 'count': count,
                           'limit': limit, 'start': entry['content_start'],
                           'end': entry['content_end']})
            if count > limit:
                start = entry['content_start'] + limit
                end = entry['content_end']
                _finding(findings,
                         'PF-LEN-INPUT' if name == '输入描述' else 'PF-LEN-SUBJECT',
                         name, start, max(start + 1, end),
                         '%s 共 %d 字，超过 %d 字上限。' % (entry['content'][:12], count, limit),
                         'format', '仅删减超限部分，不改动已合规内容。', entry['content'][-12:])
        result[name] = counts
    return {'counts': result, 'limits': limits, 'policy': 'Unicode 码点，含标点空格，排除定义前缀与条目分隔换行'}


# ---------------- 4. 配对 ----------------

PAIRS = {'{': '}', '【': '】', '<': '>', '（': '）', '(': ')'}


def check_pairs(fields, findings, enabled=True):
    if not enabled:
        return {'enabled': False, 'pairs': {}}
    result = {}
    for name, text in fields.items():
        spans = base.literal_spans(text)
        # 编号 <主体1> 是引用标记，不是音效配对；整个 token 都要跳过。
        number_tokens = [(item['start'], item['end'])
                         for item in base.number_spans(text)['all']]
        stack = []
        unclosed = []
        for index, char in enumerate(text):
            if base.in_spans(index, spans) or base.in_spans(index, number_tokens):
                continue
            if char in PAIRS:
                stack.append((index, char))
            elif char in PAIRS.values():
                if stack and PAIRS.get(stack[-1][1]) == char:
                    stack.pop()
                else:
                    unclosed.append((index, char))
        for start, char in stack:
            _finding(findings, 'PF-PAIR-OPEN', name, start, start + 1,
                     '%s 缺少配对闭合标记；闭合位置不明时只提示核对。' % char,
                     'review', '请人工确认闭合位置，不自动补写。', char)
        for start, char in unclosed:
            _finding(findings, 'PF-PAIR-OPEN', name, start, start + 1,
                     '%s 没有对应的起始标记，可能属于字幕或截断字面。' % char,
                     'review', '属于屏幕字面时保留原样。', char)
        result[name] = {'unclosed': [c for _, c in stack], 'extra': [c for _, c in unclosed]}
    return {'enabled': True, 'pairs': result}


# ---------------- 5. 格式 ----------------

def check_format(fields, findings, profile='t2v', strict_edit=False, scope='full'):
    """章节完整性只在整篇稿上判；局部稿（只交一栏）不按整篇顺序误报。"""
    expected = list(base.REF_FIELDS) + list(base.T2V_FIELDS) if profile == 'r2v' else list(base.T2V_FIELDS)
    present = [name for name in expected if name in fields]
    if scope != 'partial':
        if present != expected:
            _finding(findings, 'PF-FMT-SECTION', '', 0, 1,
                     '章节顺序异常：当前为 %s，预期为 %s。'
                     % ('→'.join(present), '→'.join(expected)), 'format',
                     '按当前项目模板顺序整理章节。', '')
        for name in present:
            if not fields[name].strip():
                _finding(findings, 'PF-FMT-EMPTY', name, 0, max(1, len(fields[name])),
                         '必填章节「%s」为空。' % name, 'format',
                         '补写正文；严格编辑模式必须填写提示。', '')
    for name, text in fields.items():
        spans = base.literal_spans(text)
        for line_no, line in enumerate(text.split('\n')):
            definitions = [m for m in base.NUMBER_RE.finditer(line)
                           if m.end() < len(line) and line[m.end()] in (':', '：')
                           and not base.in_spans(m.start(), spans)]
            if len(definitions) > 1:
                _finding(findings, 'PF-FMT-CROWD', name, definitions[1].start(), definitions[1].end(),
                         '同一行包含多条定义，应每条独立成行。', 'format', '在第二条定义前换行。', '')
        for match in base.DUP_PUNCT_RE.finditer(text):
            if base.in_spans(match.start(), spans):
                continue
            _finding(findings, 'PF-FMT-PUNCT', name, match.start(), match.end(),
                     '重复标点「%s」。' % match.group(0), 'format', '保留一个标点。', match.group(0))
        for match in base.HALF_PUNCT_RE.finditer(text):
            if base.in_spans(match.start(), spans) or base.in_spans(match.end() - 1, spans):
                continue
            _finding(findings, 'PF-FMT-PUNCT', name, match.end() - 1, match.end(),
                     '中文叙述中出现半角标点「%s」。' % match.group(0)[-1], 'format',
                     '按项目要求改为全角；台词和字幕保持原样。', match.group(0))
        for match in base.INVISIBLE_RE.finditer(text):
            if base.in_spans(match.start(), spans):
                continue
            _finding(findings, 'PF-FMT-INVISIBLE', name, match.start(), match.end(),
                     '存在不可见字符 U+%04X，疑似复制残留。' % ord(match.group(0)), 'review',
                     '确认是复制残留后再清理，字面内容保留。', '')
        # 标签归栏：视觉/听觉标签仅检查明显归栏错误，未在目录中的值只提示核对
        if name in ('视觉标签', '听觉标签') and text.strip() not in ('无', '无。', ''):
            if name == '视觉标签' and re.search(r'音色|声音|音乐|旋律', text):
                _finding(findings, 'PF-FMT-TAG', name, 0, min(len(text), 12),
                         '听觉类词出现在视觉标签中，请核对归栏。', 'review', '按标签目录核对后再调整。', text[:12])
            if name == '听觉标签' and re.search(r'镜头|运镜|画面|颜色|布局', text):
                _finding(findings, 'PF-FMT-TAG', name, 0, min(len(text), 12),
                         '视觉类词出现在听觉标签中，请核对归栏。', 'review', '按标签目录核对后再调整。', text[:12])
        # 长段循环：同一句在一段内出现三次以上
        for line in text.split('\n'):
            if len(line) < 40:
                continue
            parts = [part for part in re.split(r'[。！？；]', line) if len(part) >= 12]
            for part in set(parts):
                if parts.count(part) >= 3:
                    at = line.find(part)
                    _finding(findings, 'PF-FMT-LOOP', name, at, at + len(part),
                             '同一句在段内重复三次以上，疑似循环。', 'review',
                             '核对信息作用后只保留必要次数。', part[:20])
    if strict_edit and not fields.get('提示', '').strip():
        _finding(findings, 'PF-FMT-EMPTY', '提示', 0, 1,
                 '严格编辑稿缺少提示或操作指令。', 'format', '补写明确的操作指令。', '')
    return {'expected': expected, 'present': present}


# ---------------- 6. 时间 ----------------

def check_time(fields, findings, duration=None, decimals=3, rounding='floor'):
    duration_value = base.parse_duration(duration)
    result = {'duration': duration_value, 'verified': duration_value is not None,
              'events': [], 'ranges': []}
    for name, text in fields.items():
        spans = base.literal_spans(text)
        events = []
        for match in base.TIME_TOKEN_RE.finditer(text):
            if base.in_spans(match.start(), spans):
                continue
            events.append({'seconds': float(match.group(1)), 'start': match.start(),
                           'end': match.end(), 'token': match.group(0),
                           'raw': match.group(1)})
        # 小数位设置必须真正生效，不能只记录在 policy 里。
        for event in events:
            raw = event.get('raw') or ''
            if '.' in raw and decimals is not None:
                digits = len(raw.split('.')[1])
                if digits > int(decimals):
                    _finding(findings, 'PF-TIME-PRECISION', name, event['start'], event['end'],
                             '时间戳 %s 有 %d 位小数，超过设置的 %d 位。'
                             % (event['token'], digits, int(decimals)), 'format',
                             '按设置保留 %d 位小数（当前取整方式：%s）。'
                             % (int(decimals), rounding), event['token'])
        seen = {}
        maximum = None
        for event in events:
            seconds = event['seconds']
            if seconds in seen:
                _finding(findings, 'PF-TIME-DUP', name, event['start'], event['end'],
                         '时间戳重复：%s 与前面出现的动作时间点相同。' % event['token'],
                         'serious', '确认是否同一动作。', event['token'])
            elif maximum is not None and seconds < maximum:
                _finding(findings, 'PF-TIME-REVERSE', name, event['start'], event['end'],
                         '时间戳倒置：%s 早于前面已出现的第 %s 秒。' % (event['token'], maximum),
                         'serious', '按实际时序调整。', event['token'])
            seen.setdefault(seconds, event)
            maximum = seconds if maximum is None else max(maximum, seconds)
        grouped = {}
        for event in events:
            grouped.setdefault(event['seconds'], []).append(event)
        for seconds, group in grouped.items():
            if len(group) > 1:
                first = group[0]
                _finding(findings, 'PF-TIME-SAMESECOND', name, first['start'], first['end'],
                         '第 %s 秒包含 %d 个动作，请核对先后关系。' % (seconds, len(group)),
                         'review', '确认是否同时发生，证据不足不拆分。', first['token'])
        result['events'].extend([dict(event, field=name) for event in events])

        ranges = []
        for match in base.RANGE_RE.finditer(text):
            if base.in_spans(match.start(), spans):
                continue
            start, end = float(match.group(1)), float(match.group(2))
            ranges.append({'start': start, 'end': end, 'token': match.group(0),
                           'offset': match.start(), 'field': name})
        ranges.sort(key=lambda item: (item['offset']))
        # 区间端点同样受小数位设置约束，不能只查「第 N 秒」。
        for item in ranges:
            numbers = re.findall(r'\d+(?:\.\d+)?', item['token'])
            too_long = [value for value in numbers
                        if '.' in value and decimals is not None
                        and len(value.split('.')[1]) > int(decimals)]
            if too_long:
                _finding(findings, 'PF-TIME-PRECISION', item['field'], item['offset'],
                         item['offset'] + len(item['token']),
                         '时间区间 %s 的小数位超过设置的 %d 位。'
                         % (item['token'], int(decimals)), 'format',
                         '按设置保留 %d 位小数（当前取整方式：%s）。'
                         % (int(decimals), rounding), item['token'])
        for index, item in enumerate(ranges):
            field = item['field']
            offset = item['offset']
            token_len = len(item['token'])
            if item['start'] > item['end']:
                _finding(findings, 'PF-TIME-RANGE', field, offset, offset + token_len,
                         '时间段倒置：%s。' % item['token'], 'serious', '交换起止秒点。', item['token'])
            elif duration_value is not None and item['end'] > duration_value + 1e-6:
                _finding(findings, 'PF-TIME-OVER', field, offset, offset + token_len,
                         '时间段 %s 超出实测时长 %s 秒。' % (item['token'], duration_value),
                         'review', '按实测时长核对，不自动截断。', item['token'])
            elif duration_value is None:
                _finding(findings, 'PF-TIME-OVER', field, offset, offset + token_len,
                         '时间段 %s 未核验：目标视频时长未知。' % item['token'], 'review',
                         '时长实测后再判断是否超出。', item['token'])
            for previous in ranges[:index]:
                if previous['field'] != field:
                    continue
                if item['start'] == previous['end']:
                    continue  # 相邻端点相等合法
                if item['start'] < previous['end']:
                    nested = item['start'] > previous['start'] and item['end'] < previous['end']
                    _finding(findings, 'PF-TIME-OVERLAP', field, offset, offset + token_len,
                             ('时间段嵌套：%s 位于 %s 内部。' if nested else '时间段重叠：%s 与 %s 交叠。')
                             % (item['token'], previous['token']),
                             'serious', '按实际时序调整区间。', previous['token'])
        result['ranges'].extend(ranges)
    result['policy'] = {'decimals': decimals, 'rounding': rounding,
                        'adjacent_endpoint_equal': 'allowed'}
    return result


# ---------------- 7. 跨字段 ----------------

FACT_HINTS = ('左手', '右手', '服装', ' speaking', '说话人', '镜头', '音色', '造型')


def check_cross(fields, findings, numbers=None):
    """结构错误直接标出；事实类只给关联定位，不用关键词判错。"""
    numbers = numbers or {}
    definitions = {}
    for (kind, num), item in numbers.get('definitions', []):
        definitions.setdefault(kind, set()).add(num)
    narrative = {name: text for name, text in fields.items()
                 if name in ('总结', '自然指令', '画面元素')}
    result = {'links': []}
    for name, text in narrative.items():
        parsed = base.number_spans(text)
        for item in parsed['references']:
            if item['type'] in definitions and item['num'] in definitions[item['type']]:
                result['links'].append({'field': name, 'start': item['start'], 'end': item['end'],
                                        'token': item['token'], 'target': '定义：' + item['token']})
        for hint in FACT_HINTS:
            for match in re.finditer(re.escape(hint.strip()), text):
                if base.in_spans(match.start(), base.literal_spans(text)):
                    continue
                _finding(findings, 'PF-CROSS-FIELD', name, match.start(), match.end(),
                         '「%s」涉及可核实事实，仅提供关联定位供人工复核。' % hint.strip(),
                         'info', '结合原视频与素材核对，不用关键词直接判错。', hint.strip())
                result['links'].append({'field': name, 'start': match.start(), 'end': match.end(),
                                        'token': hint.strip(), 'target': '原视频/对应定义'})
    return result


# ---------------- 8. 复制前检查 ----------------

WHOLE_DOCUMENT_FIELDS = ('', None, '*', '整篇', '整篇质检稿', '六栏', '全部')


def preflight(diagnosis, field=None, project='t2v'):
    """按当前题最新诊断复查。

    单格复制只看该格 + 跨字段项；整篇复制必须看全部字段，
    不能按焦点字段过滤，否则别栏的问题会被漏放成「静态预检通过」。
    """
    findings = diagnosis.get('findings') or []
    whole = field in WHOLE_DOCUMENT_FIELDS
    if not whole:
        findings = [item for item in findings
                    if item['field'] == field or not item['field']]
    serious = [item for item in findings if item['level'] == 'serious']
    review = [item for item in findings if item['level'] == 'review']
    format_items = [item for item in findings if item['level'] == 'format']
    actionable = len(serious) + len(review) + len(format_items)
    return {
        'task_id': diagnosis.get('task_id'), 'field': field, 'project': project,
        'whole_document': whole, 'scope_fields': len(diagnosis.get('fields') or []),
        'doc_version': diagnosis.get('doc_version'),
        'serious': serious, 'review': review, 'format': format_items,
        'blocking': bool(serious), 'count': actionable, 'total': len(findings),
        'status': ('static_preflight_passed' if not actionable else 'findings'),
        'note': ('检查有异常，可继续复制；静态检查未完成'
                 if diagnosis.get('status') in ('error', 'incomplete') else ''),
    }


# ---------------- 9. 规则管理视图 ----------------

def builtin_rule_catalog(disabled=None):
    """内置规则目录；disabled 给定时按用户停用状态标记 enabled。"""
    off = set(str(item) for item in (disabled or []))
    return [{'id': rule_id, 'name': name, 'level': level,
             'origin': 'builtin', 'enabled': rule_id not in off}
            for rule_id, name, level in BUILTIN_RULES]


# ---------------- 整理格式 / 批量改号预览 ----------------

def format_preview(fields, findings, limits=None):
    """只把唯一确定的改动列入预览；每项的 apply 字段可被前端单独取消。"""
    edits = []
    for item in findings:
        if item['level'] != 'format':
            continue
        rule = item['rule_id']
        field = item['field']
        if field not in fields:
            continue
        if rule == 'PF-NUM-COLON':
            edits.append({'rule_id': rule, 'field': field, 'start': item['start'],
                          'end': item['end'], 'from': ':', 'to': '：', 'reason': item['reason'],
                          'certain': True})
        elif rule == 'PF-FMT-PUNCT' and len(item.get('evidence') or '') == 1:
            edits.append({'rule_id': rule, 'field': field, 'start': item['start'],
                          'end': item['end'], 'from': item['evidence'],
                          'to': item['evidence'][0], 'reason': item['reason'], 'certain': True})
    return {'edits': edits, 'count': len(edits), 'policy': '逐项可取消；只应用唯一确定的改动'}


def renumber_preview(fields, old_type, old_num, new_num, findings=None):
    """批量改号：只改有效引用，不碰台词/字幕字面、不改原稿、不改素材映射。"""
    if new_num == old_num or new_num < 1:
        return {'ok': False, 'reason': '新编号必须为正整数且不同于旧编号。', 'edits': []}
    old_token = '<%s%d>' % (old_type, old_num)
    new_token = '<%s%d>' % (old_type, new_num)
    edits = []
    conflicts = []
    for name, text in fields.items():
        parsed = base.number_spans(text)
        for item in parsed['all']:
            if item['token'] != old_token:
                continue
            edits.append({'field': name, 'start': item['start'], 'end': item['end'],
                          'from': old_token, 'to': new_token, 'definition': bool(item['colon'])})
        if new_token in text:
            conflicts.append(name)
    all_text = '\n'.join(fields.values())
    if re.search(re.escape(new_token) + r'\s*[：:]', all_text):
        conflicts.append('定义区')
    return {'ok': not conflicts, 'reason': '新编号已存在，改号会冲突。' if conflicts else '',
            'edits': edits, 'conflicts': conflicts, 'undo': 'single-step',
            'scope': '有效定义与引用；字面编号、台词、字幕、素材映射不改'}


# ---------------- 统一入口 ----------------

def diagnose(payload):
    """统一诊断入口。

    payload: {task_id, project, template, role, fields, assets, duration,
              limits, rules, options:{pairs, format, numbers, times, cross, assets, length}}
    返回统一诊断结果；任何单模块失败都降级为 incomplete 并带 error，不影响其余模块。
    """
    task_id = str(payload.get('task_id') or '')
    project = 'r2v' if payload.get('project') == 'r2v' else 't2v'
    profile = 'r2v' if project == 'r2v' else 't2v'
    fields = base.field_texts(payload.get('fields'))
    options = payload.get('options') or {}
    findings = []
    modules = {}
    errors = []

    def run(name, function):
        if options.get(name) is False:
            modules[name] = {'skipped': True}
            return None
        try:
            value = function()
            modules[name] = {'ok': True}
            return value
        except Exception as exc:  # 单项失败不拖垮整篇检查
            errors.append('%s: %s' % (name, exc))
            modules[name] = {'ok': False, 'error': str(exc)}
            return None

    scope = payload.get('scope') or 'full'
    numbers = run('numbers', lambda: check_numbers(fields, findings, scope))
    run('assets', lambda: check_assets(payload.get('assets'), fields, findings))
    lengths = run('length', lambda: check_lengths(fields, findings, payload.get('limits')))
    run('pairs', lambda: check_pairs(fields, findings, options.get('pairs', True)))
    run('format', lambda: check_format(fields, findings, profile,
                                       bool(options.get('strict_edit')), scope))
    time_result = run('times', lambda: check_time(
        fields, findings, payload.get('duration'),
        int((payload.get('settings') or {}).get('decimals') or 3),
        (payload.get('settings') or {}).get('rounding') or 'floor'))
    cross = run('cross', lambda: check_cross(fields, findings, numbers))

    # 用户自定义规则（已按项目/模板/字段/稿件角色过滤）走统一 finding 结构
    custom = run('custom_rules', lambda: check_custom_rules(
        payload.get('rules') or [], fields, findings,
        project, payload.get('template') or '', payload.get('role') or 'annotated',
        payload.get('docs')))
    findings = _dedupe(findings)
    # 用户停用的内置规则在这里统一过滤：检查照跑，只是不报。
    off_builtin = set(str(item) for item in (payload.get('disabled_builtin') or []))
    if off_builtin:
        findings = [item for item in findings if item['rule_id'] not in off_builtin]
        for index, item in enumerate(findings, 1):
            item['id'] = 'PF-%04d' % index
    status = 'error' if errors and not findings else ('incomplete' if errors else 'findings' if findings else 'ok')
    return {
        'version': VERSION, 'task_id': task_id, 'project': project,
        'profile': profile, 'scope': scope,
        'role': payload.get('role') or 'annotated',
        'template': payload.get('template') or '',
        'doc_version': doc_version(fields, task_id),
        'fields': list(fields), 'findings': findings,
        'counts': {level: sum(1 for item in findings if item['level'] == level)
                   for level in LEVEL_ORDER},
        'modules': modules, 'errors': errors, 'status': status,
        'numbers': numbers, 'time': time_result, 'custom': custom,
        'lengths': lengths or {'counts': {}, 'limits': DEFAULT_LIMITS},
        'links': (cross or {}).get('links', []),
        'media_status': 'not_run', 'semantic_status': 'not_run',
        'note': '静态预检；语义与音画事实留给人工，不声称质检完成。',
    }


ROLE_TO_DOC = {'annotated': 'annotated', 'annotate': 'annotated',
               'quality': 'quality', 'machine': 'machine',
               'draft': 'machine', 'caption': 'machine'}


def check_custom_rules(rules, fields, findings, project='t2v', template='',
                       role='annotated', docs=None):
    """自定义规则与内置规则走同一套生效范围：项目 / 模板 / 稿件角色 / 字段。

    范围不符的规则必须完全不参与，否则切题、切项目会串用别的规则。
    """
    applied = 0
    doc_key = ROLE_TO_DOC.get(str(role or '').lower(), 'annotated')
    for rule in rules or []:
        if not rule.get('enabled', True):
            continue
        pattern = rule.get('pattern') or ''
        if not pattern:
            continue
        rule_project = str(rule.get('project') or '').strip().lower()
        if rule_project in ('t2v', 'r2v') and rule_project != project:
            continue
        rule_template = str(rule.get('template') or '').strip()
        if rule_template and template and rule_template != template:
            continue
        rule_docs = [str(item) for item in (rule.get('docs') or [])]
        if rule_docs:
            allowed_docs = set(str(item) for item in (docs or [doc_key]))
            if not (set(rule_docs) & allowed_docs):
                continue
        allowed_fields = rule.get('fields') or list(fields)
        for name, text in fields.items():
            if allowed_fields and name not in allowed_fields:
                continue
            try:
                iterator = re.finditer(pattern, text) if rule.get('match') == 'regex' \
                    else re.finditer(re.escape(pattern), text)
                for match in iterator:
                    if not match.group(0):
                        continue
                    _finding(findings, 'CUSTOM-' + str(rule.get('id') or 'rule'), name,
                             match.start(), match.end(),
                             rule.get('name') or '自定义规则命中',
                             rule.get('level') or 'review',
                             rule.get('example_ok') or '', match.group(0))
                    applied += 1
            except re.error:
                continue
    return {'applied': applied}
