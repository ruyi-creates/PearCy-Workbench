"""PearCy 智能校对统一诊断引擎。

九项编辑辅助（编号/素材/字数/配对/格式/时间/跨字段/复制前检查/规则管理）
共用本模块产出的统一诊断结果。纯本地计算：不联网、不接模型、不改稿件。

诊断项结构（finding）：
    id, rule_id, field, start, end, level, reason, fix, evidence
    start/end 为 Python Unicode 码点偏移，前端负责换算成 UTF-16 Range。

分级：serious=确定结构错误；format=确定格式问题；review=待核对；info=关联定位。
规则冲突或证据不足时一律降为 review，不自动判错。
"""
import difflib
import hashlib
import json
from pathlib import Path
import re

from . import proof_base as base

from client_paths import VERSION
DEFAULT_LIMITS = {'input': 50, 'scene': 150, 'subject': 300, 'summary': 80}

# 内置规则：id 稳定，供 UI 逐条启停；自定义规则由 rule_library 单独存放。
BUILTIN_RULES = (
    ('PF-NUM-DUP', '编号重复定义', 'serious'),
    ('PF-NUM-UNDEF', '引用编号缺定义', 'serious'),
    ('PF-NUM-SKIP', '编号跳号', 'review'),
    ('PF-NUM-SPACE', '编号内多余空格', 'format'),
    ('PF-NUM-BARE', '裸编号缺少尖括号', 'format'),
    ('PF-NUM-COLON', '定义使用半角冒号', 'format'),
    ('PF-NUM-UNUSED', '已定义编号未显式引用', 'review'),
    ('PF-NUM-MISS-INST', '已定义主体在自然指令中漏引', 'review'),
    ('PF-IMG-INDEP', '输入图片描述不独立', 'review'),
    ('PF-ASSET-MISSING', '引用编号不在素材清单', 'review'),
    ('PF-ASSET-UNLISTED', '已下载参考素材在输入描述中漏写', 'review'),
    ('PF-ASSET-STATE', '素材文件状态异常', 'review'),
    ('PF-LEN-INPUT', '输入描述超出字数上限', 'format'),
    ('PF-LEN-SCENE', '场景定义超出字数上限', 'format'),
    ('PF-LEN-SUBJECT', '主体定义超出字数上限', 'format'),
    ('PF-LEN-SUMMARY', '总结概括超出字数上限', 'format'),
    ('PF-PAIR-OPEN', '成对符号缺少闭合', 'review'),
    ('PF-WIDTH-WRAPPER', '包裹符号全半角混用', 'format'),
    ('PF-SPACE-TRIM', '行首或行尾多余空格', 'format'),
    ('PF-SPACE-COLON', '编号定义冒号后多余空格', 'format'),
    ('PF-SPACE-TAG', '编号两侧多余空格', 'format'),
    ('PF-SPACE-BLANK', '正文多余空行', 'format'),
    ('PF-FMT-SECTION', '章节缺漏或顺序异常', 'format'),
    ('PF-FMT-EMPTY', '必填章节为空', 'format'),
    ('PF-FMT-CROWD', '多条定义挤在同一行', 'format'),
    ('PF-FMT-PUNCT', '重复标点或中文半角标点', 'format'),
    ('PF-FMT-PROSE-PUNCT', '正文使用违规标点（分号/引号）', 'format'),
    ('PF-FMT-ENDPUNCT', '段尾标点不完整', 'review'),
    ('PF-FMT-TAG', '标签写法或归栏异常', 'format'),
    ('PF-FMT-REFTAG', '参考关系标签写法不规范', 'format'),
    ('PF-WORD-COLOR', '单独使用深色/浅色等模糊颜色', 'review'),
    ('PF-WORD-WEAK', '使用慎用模糊副词或泛词', 'review'),
    ('PF-TONE-REAL', '实拍基调含写实/纪实/随手拍等泛词', 'review'),
    ('PF-SUBJECT-LANG', '主体含普通话/标准英语冗余语种说明', 'review'),
    ('PF-SUMMARY-SPEC', '总结含音色参考或时间戳/运镜违规写法', 'review'),
    ('PF-TYPO-DUP', '明确错字、叠词或的地语病', 'format'),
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

_TAG_CATALOG_CACHE = None

UNAMBIGUOUS_TYPOS = {
    '眼晴': '眼睛', '帽孑': '帽子', '袖孑': '袖子', '鞋孑': '鞋子',
    '胳搏': '胳膊', '篮色': '蓝色', '帐蓬': '帐篷', '账篷': '帐篷',
    '水面倒影着': '水面倒映着', '水中倒影着': '水中倒映着', '地面倒影着': '地面倒映着',
    '陆地版块': '陆地板块', '地壳版块': '地壳板块', '披头散法': '披头散发',
    '震耳欲笼': '震耳欲聋', '目不转晴': '目不转睛', '川流不熄': '川流不息',
    '一望无迹': '一望无际', '错落有至': '错落有致', '腾空而奇': '腾空而起',
    '措手不急': '措手不及', '镜头缓慢推劲': '镜头缓慢推进', '镜头上遥': '镜头上摇',
    '镜头下遥': '镜头下摇', '切换至下一桢': '切换至下一帧', '首桢画面': '首帧画面',
    '尾桢画面': '尾帧画面', '画面中秧': '画面中央', '背景音月': '背景音乐',
    '环境底燥': '环境底噪', '持续的底燥声': '持续的底噪声', '发出轰呜声': '发出轰鸣声',
    '低沉的轰呜': '低沉的轰鸣', '轻微的呼息声': '轻微的呼吸声', '耀眼的光茫': '耀眼的光芒',
    '闪烁的星茫': '闪烁的星芒', '轮廓清淅': '轮廓清晰', '模湖不清': '模糊不清',
    '金壁辉煌': '金碧辉煌',
}
DE_DI_GRAMMAR_RE = re.compile(
    r'(饶有兴趣|兴致勃勃|缓慢|快速|轻轻|慢慢|安静|大声|仔细|认真|高兴|愤怒|小心|默默|悄悄|急忙|连忙)的'
    r'(向下|向上|向左|向右|往前|往后)?(看|走|跑|转|说|站|坐|推|拉|点头|摇头|停下|起身)'
)
DUP_WORDS_RE = re.compile(r'的的|有有|镜头镜头|着着|分解分解|脖颈处脖颈处')
BARE_NUM_RE = re.compile(r'(?<![<＜a-zA-Z0-9])(主体|场景|画面元素)[ \t]*(\d+)(?![\d>＞])')
COLON_SPACE_RE = re.compile(r'<\s*(?:图片|视频|音频|主体|场景)\s*\d+\s*>[ \t]*[：:][ \t]+')
TAG_EDGE_SPACE_RE = re.compile(
    r'(?:(?<=[\u4e00-\u9fff，。！？；：、])[ \t]+<(?:图片|视频|音频|主体|场景)\d+>|'
    r'<(?:图片|视频|音频|主体|场景)\d+>[ \t]+(?=[\u4e00-\u9fff，。！？；：、]))'
)
FULLWIDTH_TAG_RE = re.compile(r'[＜<]\s*(?:主体|场景|画面元素|图片|视频|音频)\s*\d+\s*[＞>]')
FULLWIDTH_BRACE_RE = re.compile(r'｛[^｛｝\n]*｝')
HALF_MUSIC_RE = re.compile(r'\(\s*(?:背景(?:音乐|配乐)|背景中.*?(?:播放|音乐)|配乐|BGM\b|音乐(?:是|为|继续|渐|淡))[^()\n]*\)', re.I)
CLOSED_HALF_PUNCT_RE = re.compile(r'(?:[}】）][,;:!?]|>[,;!?])(?=[\u4e00-\u9fff]|\s|$)')


def _tag_key(value):
    return re.sub(r'\s*-\s*', '-', str(value or '').strip()).replace('实体/IP', '实体/ip')


def _load_tag_catalog():
    global _TAG_CATALOG_CACHE
    if _TAG_CATALOG_CACHE is not None:
        return _TAG_CATALOG_CACHE
    path = Path(__file__).with_name('tag_catalog.json')
    if not path.is_file():
        _TAG_CATALOG_CACHE = {}
        return _TAG_CATALOG_CACHE
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        out = {
            field: {_tag_key(item['name']) for item in (data.get(key) or []) if isinstance(item, dict) and item.get('name')}
            for field, key in (('任务类型', 'tasks'), ('视觉标签', 'visual'), ('听觉标签', 'audio'))
        }
        for field, values in (data.get('user_confirmed_extensions') or {}).items():
            out.setdefault(field, set()).update(_tag_key(v) for v in (values or []))
        _TAG_CATALOG_CACHE = out
    except (OSError, ValueError, TypeError):
        _TAG_CATALOG_CACHE = {}
    return _TAG_CATALOG_CACHE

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
KNOWN_STATES = {'known', 'ready', 'ok', 'complete', 'downloaded', 'decoded', 'reused', 'identified', '已下载', '已导入'}


def _asset_index(asset):
    raw = asset.get('index')
    if raw is not None and str(raw).strip().isdigit():
        return int(raw)
    aid = str(asset.get('id') or '')
    if '#' in aid:
        tail = aid.rsplit('#', 1)[-1].strip()
        if tail.isdigit():
            return int(tail)
    match = re.search(r'(\d+)', str(asset.get('label') or ''))
    return int(match.group(1)) if match else 0


def check_assets(assets, fields, findings):
    """只用当前题真实清单；目标视频不参与；清单不完整时降级为待核对。"""
    catalog = {}
    role_catalog = {}
    role_counts = {}
    complete = True
    for asset in assets or []:
        role = asset.get('role') or ''
        kind = ROLE_TO_TYPE.get(role)
        if not kind or role in ('target', 'target_video'):
            continue
        ready = bool(asset.get('ready'))
        status = str(asset.get('status') or asset.get('status_code') or '').lower()
        code = str(asset.get('status_code') or '').lower()
        effective = code if code in KNOWN_STATES else status
        if not ready:
            if effective and effective not in KNOWN_STATES:
                complete = False
            if asset.get('ready') is False or effective in ('missing', 'failed', 'downloading', 'queued'):
                complete = False
        idx = _asset_index(asset)
        role_counts[kind] = role_counts.get(kind, 0) + 1
        r_idx = int(asset.get('role_index') or role_counts[kind])
        entry = {
            'status': ('ready' if ready else (effective or 'unknown')),
            'ready': ready,
            'index': idx,
            'role_index': r_idx,
            'label': asset.get('label') or asset.get('original_filename') or '',
        }
        if idx > 0:
            catalog.setdefault(kind, {})[idx] = entry
        role_catalog.setdefault(kind, {})[r_idx] = entry
    declared_complete = bool((assets and not any(
        a.get('manifest') in ('incomplete', 'parsing') for a in assets)))
    result = {'catalog': catalog, 'complete': complete and declared_complete,
              'excluded': ['target', 'target_video']}
    for name, text in fields.items():
        parsed = base.number_spans(text)
        for item in parsed['all']:
            if item['type'] not in ('图片', '视频', '音频'):
                continue
            kind_map = catalog.get(item['type'], {})
            entry = kind_map.get(item['num'])
            # 兼容旧批次跨角色全局顺编（如仅有 1 条参考视频但旧索引为 4，文稿写 <视频1>）：
            # 当该角色存在全局高编号且按角色内顺序 1..N 恰能对应时，视为已关联。
            if not entry and kind_map and all(k > len(kind_map) for k in kind_map):
                entry = role_catalog.get(item['type'], {}).get(item['num'])
            if not entry:
                reason = ('%s 不在当前题素材清单中。' % item['token']) if result['complete'] \
                    else ('%s 不在当前已知清单中；清单可能尚未完整解析，待核对。' % item['token'])
                _finding(findings, 'PF-ASSET-MISSING', name, item['start'], item['end'],
                         reason, 'review' if not result['complete'] else 'serious',
                         '清单确定后再判断编号是否存在；当前不自动改稿。', item['token'])
            elif not entry['ready'] and entry['status'] in ('missing', 'failed', 'downloading', 'queued', 'unknown'):
                _finding(findings, 'PF-ASSET-STATE', name, item['start'], item['end'],
                         '%s 在清单中但文件状态为 %s。' % (item['token'], entry['status']),
                         'review', '说明文件状态，不据此改动稿件。', item['token'])
    if '输入描述' in fields and result['complete'] and catalog:
        input_parsed = base.number_spans(fields['输入描述'])
        mentioned = {(item['type'], item['num']) for item in input_parsed['all']
                     if item['type'] in ('图片', '视频', '音频')}
        for kind, kind_map in catalog.items():
            for idx, entry in sorted(kind_map.items()):
                if (kind, idx) not in mentioned and (kind, entry['role_index']) not in mentioned:
                    token = '<%s%d>' % (kind, entry['role_index'])
                    _finding(findings, 'PF-ASSET-UNLISTED', '输入描述', 0, max(1, min(12, len(fields['输入描述']))),
                             '本题参考素材 %s（%s）尚未在输入描述中列出。' % (token, entry.get('label') or kind),
                             'review', '核对并在输入描述中补写 %s：。' % token, token)
    return result


# ---------------- 3. 字数 ----------------

_SUMMARY_PREFIX_RE = re.compile(
    r'^(?:(?:参考|将|按|基于|严格编辑|创意编辑|编辑|向前延长|向后延长|延长|续写)[^。\n]*?(?:<图片\d+>|<视频\d+>|<音频\d+>|首帧|尾帧|关键帧)[^。\n]*?[，,])+'
)


def _summary_core_text(text):
    clean = str(text or '').strip()
    m = _SUMMARY_PREFIX_RE.match(clean)
    return clean[m.end():].strip() if m else clean


def check_lengths(fields, findings, limits=None):
    limits = dict(DEFAULT_LIMITS, **(limits or {}))
    result = {}
    for name, text in fields.items():
        if name in ('输入描述', '场景', '主体'):
            limit_key = {'输入描述': 'input', '场景': 'scene', '主体': 'subject'}[name]
            rule_id = {'输入描述': 'PF-LEN-INPUT', '场景': 'PF-LEN-SCENE', '主体': 'PF-LEN-SUBJECT'}[name]
            limit = int(limits[limit_key])
            counts = []
            for entry in base.definition_entries(text, name):
                count = base.cp_len(entry['content'])
                counts.append({'num': entry['num'], 'kind': entry['type'], 'count': count,
                               'limit': limit, 'start': entry['content_start'],
                               'end': entry['content_end']})
                if count > limit:
                    start = entry['content_start'] + limit
                    end = entry['content_end']
                    _finding(findings, rule_id, name, start, max(start + 1, end),
                             '%s 共 %d 字，超过 %d 字上限。' % (entry['content'][:12], count, limit),
                             'format', '仅删减超限部分，不改动已合规内容。', entry['content'][-12:])
            result[name] = counts
        elif name == '总结' and text.strip():
            limit = int(limits.get('summary', 80))
            core = _summary_core_text(text)
            count = base.cp_len(core)
            result[name] = [{'num': 1, 'kind': '总结', 'count': count, 'limit': limit,
                             'start': 0, 'end': len(text)}]
            if count > limit:
                _finding(findings, 'PF-LEN-SUMMARY', name, 0, len(text),
                         '总结内容概括（扣除任务前置）共 %d 字，超过 %d 字上限。' % (count, limit),
                         'format', '精简总结核心事件至 %d 字以内。' % limit, core[-14:])
    return {'counts': result, 'limits': limits, 'policy': 'Unicode 码点，含标点空格，排除定义前缀与条目分隔换行'}


# ---------------- 4. 配对 ----------------

PAIRS = {'{': '}', '【': '】', '<': '>', '（': '）', '(': ')', '《': '》', '“': '”'}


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
    if profile == 'r2v':
        ref_fields = [n for n in base.REF_FIELDS if n != '提示' or strict_edit or '提示' in fields]
        expected = ref_fields + list(base.T2V_FIELDS)
    else:
        expected = list(base.T2V_FIELDS)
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
                         '补写该章节正文。', '')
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
        for match in CLOSED_HALF_PUNCT_RE.finditer(text):
            pos = match.end() - 1
            if base.in_spans(pos, spans):
                continue
            _finding(findings, 'PF-FMT-PUNCT', name, pos, pos + 1,
                     '闭合符号后出现半角标点「%s」。' % text[pos], 'format',
                     '中文叙述中改为全角标点；台词和字幕保持原样。', text[pos])
        for match in base.INVISIBLE_RE.finditer(text):
            if base.in_spans(match.start(), spans):
                continue
            _finding(findings, 'PF-FMT-INVISIBLE', name, match.start(), match.end(),
                     '存在不可见字符 U+%04X，疑似复制残留。' % ord(match.group(0)), 'review',
                     '确认是复制残留后再清理，字面内容保留。', '')

        # --- Skill 2.4.0 空格、空行、全半角、裸编号、段尾标点、错字/叠词 ---
        line_offset = 0
        lines_with_ends = text.splitlines(keepends=True)
        non_empty_indices = [i for i, ln in enumerate(lines_with_ends) if ln.strip()]
        first_ne = non_empty_indices[0] if non_empty_indices else -1
        last_ne = non_empty_indices[-1] if non_empty_indices else -1
        for idx, raw_line in enumerate(lines_with_ends):
            line_body = raw_line.rstrip('\r\n')
            if not line_body.strip():
                if first_ne < idx < last_ne and not base.in_spans(line_offset, spans):
                    _finding(findings, 'PF-SPACE-BLANK', name, line_offset,
                             line_offset + max(1, len(raw_line)),
                             '正文段落间存在多余空行，段落间用单个换行即可。', 'format',
                             '删除多余空白行。', '')
                line_offset += len(raw_line)
                continue
            if line_body != line_body.strip():
                lead = len(line_body) - len(line_body.lstrip(' \t\u3000'))
                if lead > 0 and not base.in_spans(line_offset, spans):
                    _finding(findings, 'PF-SPACE-TRIM', name, line_offset, line_offset + lead,
                             '行首存在多余排版空格。', 'format', '删除行首多余空格。', line_body[:lead])
                trail = len(line_body) - len(line_body.rstrip(' \t\u3000'))
                if trail > 0 and not base.in_spans(line_offset + len(line_body) - trail, spans):
                    t_start = line_offset + len(line_body) - trail
                    _finding(findings, 'PF-SPACE-TRIM', name, t_start, t_start + trail,
                             '行尾存在多余排版空格。', 'format', '删除行尾多余空格。', line_body[-trail:])
            stripped = line_body.strip()
            end_pos = line_offset + len(line_body.rstrip())
            if (name not in ('任务类型', '视觉标签', '听觉标签', '参考关系标签', '提示')
                    and stripped.endswith(('，', ',', '；', ';', '：', ':', '、'))
                    and not base.in_spans(max(line_offset, end_pos - 1), spans)):
                _finding(findings, 'PF-FMT-ENDPUNCT', name, max(line_offset, end_pos - 1), end_pos,
                         '段尾停在「%s」，请核对句子是否完整或漏写句号。' % stripped[-1], 'review',
                         '确认句子完整后改为句号或补全后续内容。', stripped[-1])
            line_offset += len(raw_line)

        for match in COLON_SPACE_RE.finditer(text):
            if base.in_spans(match.start(), spans):
                continue
            _finding(findings, 'PF-SPACE-COLON', name, match.start(), match.end(),
                     '编号定义冒号后存在多余空格。', 'format', '定义全角冒号后直接接正文，不留空格。', match.group(0))
        for match in TAG_EDGE_SPACE_RE.finditer(text):
            if base.in_spans(match.start(), spans):
                continue
            _finding(findings, 'PF-SPACE-TAG', name, match.start(), match.end(),
                     '编号旁存在多余排版空格：%s。' % match.group(0), 'format',
                     '删除中文叙述中紧贴编号的多余空格。', match.group(0))
        for match in FULLWIDTH_TAG_RE.finditer(text):
            tok = match.group(0)
            if ('＜' in tok or '＞' in tok) and not base.in_spans(match.start(), spans):
                _finding(findings, 'PF-WIDTH-WRAPPER', name, match.start(), match.end(),
                         '编号使用了全角尖括号「%s」。' % tok, 'format',
                         '改为半角尖括号 <%s>。' % tok.strip('＜＞<> '), tok)
        for match in FULLWIDTH_BRACE_RE.finditer(text):
            if not base.in_spans(match.start(), spans):
                _finding(findings, 'PF-WIDTH-WRAPPER', name, match.start(), match.end(),
                         '人声台词使用了全角大括号｛｝。', 'format', '外层改为半角大括号 {}。', match.group(0)[:16])
        if name == '自然指令':
            for match in HALF_MUSIC_RE.finditer(text):
                if not base.in_spans(match.start(), spans):
                    _finding(findings, 'PF-WIDTH-WRAPPER', name, match.start(), match.end(),
                             '背景音乐描述使用了半角括号 ()。', 'format', '外层改为全角括号 （）。', match.group(0)[:20])
        for match in BARE_NUM_RE.finditer(text):
            if base.in_spans(match.start(), spans):
                continue
            _finding(findings, 'PF-NUM-BARE', name, match.start(), match.end(),
                     '裸编号「%s」缺少尖括号。' % match.group(0), 'format',
                     '写成 <%s%s>。' % (match.group(1), match.group(2)), match.group(0))
        for typo, right in UNAMBIGUOUS_TYPOS.items():
            pos = text.find(typo)
            while pos >= 0:
                if not base.in_spans(pos, spans):
                    _finding(findings, 'PF-TYPO-DUP', name, pos, pos + len(typo),
                             '疑似错字「%s」。' % typo, 'format', '改为「%s」。' % right, typo)
                pos = text.find(typo, pos + len(typo))
        for match in DUP_WORDS_RE.finditer(text):
            if not base.in_spans(match.start(), spans):
                _finding(findings, 'PF-TYPO-DUP', name, match.start(), match.end(),
                         '明确叠写词「%s」。' % match.group(0), 'format',
                         '删除重复字词。', match.group(0))
        for match in re.finditer(r'倒影出(?!现)', text):
            if not base.in_spans(match.start(), spans):
                _finding(findings, 'PF-TYPO-DUP', name, match.start(), match.end(),
                         '疑似错字「倒影出」。', 'format', '改为「倒映出」。', '倒影出')
        for match in DE_DI_GRAMMAR_RE.finditer(text):
            if not base.in_spans(match.start(), spans):
                fixed = match.group(0).replace('的', '地', 1)
                _finding(findings, 'PF-TYPO-DUP', name, match.start(), match.end(),
                         '修饰动作处疑似误用「的」：「%s」。' % match.group(0), 'review',
                         '改为「%s」。' % fixed, match.group(0))

        # --- 标签目录精确校验（任务类型 / 视觉标签 / 听觉标签 / 参考关系标签） ---
        if name in ('任务类型', '视觉标签', '听觉标签') and text.strip() not in ('无', '无。', ''):
            catalog = _load_tag_catalog()
            if re.search(r'\s[｜|]|[｜|]\s|\s-|-\s|(?<![｜])\|(?![｜])|丨|实体/IP|[。.]$', text.strip()):
                _finding(findings, 'PF-FMT-TAG', name, 0, min(len(text), 24),
                         '标签写法不规范（需用全角｜分隔、连字符两侧无空格、实体/ip小写、末尾无句号）。',
                         'format', '按规范调整分隔符、空格与实体/ip小写。', text.strip()[:24])
            if '物体参考' in text:
                p = text.find('物体参考')
                _finding(findings, 'PF-FMT-TAG', name, p, p + 4,
                         '标签别名「物体参考」，规范术语为「物品参考」。', 'format', '改为「物品参考」。', '物体参考')
            if catalog:
                for part in re.split(r'[｜|丨\n]', text):
                    clean = part.strip().rstrip('。.')
                    if not clean or clean in ('无',):
                        continue
                    key = _tag_key(clean)
                    if name in catalog and key not in catalog[name]:
                        other = [f for f, tags in catalog.items() if f != name and key in tags]
                        at = max(0, text.find(clean))
                        if other:
                            _finding(findings, 'PF-FMT-TAG', name, at, at + len(clean),
                                     '标签「%s」归栏错误，应属于「%s」。' % (clean, '或'.join(other)),
                                     'format', '移至对应标签栏。', clean)
                        else:
                            _finding(findings, 'PF-FMT-TAG', name, at, at + len(clean),
                                     '标签「%s」不在标准标签清单中，请核对是否别名或新增。' % clean,
                                     'review', '按标签清单核对，不自动替换。', clean)
            else:
                if name == '视觉标签' and re.search(r'音色|声音|音乐|旋律', text):
                    _finding(findings, 'PF-FMT-TAG', name, 0, min(len(text), 12),
                             '听觉类词出现在视觉标签中，请核对归栏。', 'review', '按标签目录核对后再调整。', text[:12])
                if name == '听觉标签' and re.search(r'镜头|运镜|画面|颜色|布局', text):
                    _finding(findings, 'PF-FMT-TAG', name, 0, min(len(text), 12),
                             '视觉类词出现在听觉标签中，请核对归栏。', 'review', '按标签目录核对后再调整。', text[:12])
        if name == '参考关系标签' and text.strip():
            raw_ref = text.strip()
            norm_ref = {'yes': '是', 'no': '否', '是': '是', '否': '否'}.get(raw_ref.rstrip('。.,，').lower())
            if norm_ref and text != norm_ref:
                _finding(findings, 'PF-FMT-REFTAG', name, 0, len(text),
                         '参考关系标签统一为「是」或「否」，无多余空格与尾标点。', 'format',
                         '改为「%s」。' % norm_ref, text)
            elif not norm_ref:
                _finding(findings, 'PF-FMT-REFTAG', name, 0, len(text),
                         '参考关系标签应为「是」或「否」，当前为「%s」。' % raw_ref[:16], 'review',
                         '核对参考关系后填写「是」或「否」。', raw_ref[:16])

        # --- 正文违规标点（分号/引号）与禁用/慎用词（跳过台词与字幕字面量） ---
        if name in ('输入描述', '基调', '场景', '主体', '画面元素', '总结', '自然指令'):
            for match in re.finditer(r'[；“”]', text):
                if not base.in_spans(match.start(), spans):
                    _finding(findings, 'PF-FMT-PROSE-PUNCT', name, match.start(), match.end(),
                             '正文出现违规标点「%s」（手册要求正文只用逗号、句号、顿号）。' % match.group(0),
                             'format', '改为逗号/句号或移除多余引号（台词用{}、字幕用【】）。', match.group(0))
            for match in re.finditer(r'深色|浅色|深浅相间', text):
                if not base.in_spans(match.start(), spans):
                    _finding(findings, 'PF-WORD-COLOR', name, match.start(), match.end(),
                             '单独使用模糊颜色「%s」，应写具体色相（如深蓝色、浅灰色）。' % match.group(0),
                             'review', '写明具体颜色或辨不清时省略。', match.group(0))
            for match in re.finditer(r'均为|微微|慢慢|缓缓', text):
                if not base.in_spans(match.start(), spans):
                    _finding(findings, 'PF-WORD-WEAK', name, match.start(), match.end(),
                             '慎用泛词/弱副词「%s」，请核对是否可改为更具体的动作或状态描述。' % match.group(0),
                             'review', '优先写具体幅度、方向或速度。', match.group(0))

        # --- 2026-12-15 细则：实拍基调、主体冗余语种、总结禁写音色参考/时间戳/运镜 ---
        if name == '基调':
            for match in re.finditer(r'写实风格|色彩真实自然|写实|纪实|随手拍', text):
                if not base.in_spans(match.start(), spans):
                    _finding(findings, 'PF-TONE-REAL', name, match.start(), match.end(),
                             '基调出现「%s」（12-15 规范：实拍类视频不写写实/纪实，不用随手拍泛词）。' % match.group(0),
                             'review', '若为实拍请删去，或改为具体体裁/画面质感。', match.group(0))
        if name == '主体':
            for match in re.finditer(r'普通话|标准的?英语|标准英文', text):
                if not base.in_spans(match.start(), spans):
                    _finding(findings, 'PF-SUBJECT-LANG', name, match.start(), match.end(),
                             '主体出现「%s」（12-15 规范：普通话或标准英语无需在主体概述语种）。' % match.group(0),
                             'review', '删去该语种说明（其他外语或方言仍需写明）。', match.group(0))
        if name == '总结':
            task_type_text = fields.get('任务类型') or ''
            if '音色参考' in task_type_text:
                for match in re.finditer(r'参考\s*<(?:音频|视频)\d+>(?:\s*/\s*<(?:音频|视频)\d+>)?\s*中的音色', text):
                    if not base.in_spans(match.start(), spans):
                        _finding(findings, 'PF-SUMMARY-SPEC', name, match.start(), match.end(),
                                 '音色参考不在总结字段体现（12-15 规范：总结只写目标视频梗概）。',
                                 'review', '删去音色参考前置，保留目标视频梗概。', match.group(0))
            for match in re.finditer(r'第\s*\d+(?:\.\d+)?\s*秒|运镜|推镜|拉镜', text):
                if not base.in_spans(match.start(), spans):
                    _finding(findings, 'PF-SUMMARY-SPEC', name, match.start(), match.end(),
                             '总结字段出现时间戳或运镜词「%s」，应仅概括核心内容。' % match.group(0),
                             'review', '将时间戳和运镜描述移至自然指令。', match.group(0))

        # --- 输入描述：每张图片必须独立描述，禁止借用其他素材 ---
        if name == '输入描述':
            for entry in base.definition_entries(text, '输入描述'):
                if entry['type'] != '图片':
                    continue
                own_token = '<图片%d>' % entry['num']
                content = entry['content']
                c_spans = base.literal_spans(content)
                for ref in base.NUMBER_RE.finditer(content):
                    if base.in_spans(ref.start(), c_spans):
                        continue
                    tm = base.NUMBER_TOKEN_RE.match(ref.group(1))
                    if tm and tm.group(1) in ('图片', '视频', '音频') and ref.group(0) != own_token:
                        abs_s = entry['content_start'] + ref.start()
                        abs_e = entry['content_start'] + ref.end()
                        _finding(findings, 'PF-IMG-INDEP', name, abs_s, abs_e,
                                 '%s 的输入描述借用了 %s，输入图片描述需各自独立。' % (own_token, ref.group(0)),
                                 'review', '直接描述本图可见的人物、物品或状态，不跨图依赖。', ref.group(0))
                        break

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

    # --- 跨字段：已定义主体在「自然指令」中漏引（总结不能替代自然指令） ---
    if '主体' in fields and '自然指令' in fields:
        subj_defs = base.number_spans(fields['主体'])['definitions']
        inst_text = fields['自然指令']
        inst_refs = {(it['type'], it['num']) for it in base.number_spans(inst_text)['all']}
        has_group_in_inst = any(w in inst_text for w in base.GROUP_WORDS)
        if not has_group_in_inst:
            for item in subj_defs:
                if item['type'] == '主体' and ('主体', item['num']) not in inst_refs:
                    _finding(findings, 'PF-NUM-MISS-INST', '主体', item['start'], item['end'],
                             '已定义 %s，但「自然指令」未引用该主体（总结中的引用不能替代自然指令）。' % item['token'],
                             'review', '核对自然指令是否漏写该主体动作或归属。', item['token'])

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
        elif rule == 'PF-SPACE-TRIM':
            edits.append({'rule_id': rule, 'field': field, 'start': item['start'],
                          'end': item['end'], 'from': item.get('evidence') or ' ',
                          'to': '', 'reason': item['reason'], 'certain': True})
        elif rule == 'PF-TYPO-DUP' and (item.get('evidence') or '') in UNAMBIGUOUS_TYPOS:
            wrong = item['evidence']
            edits.append({'rule_id': rule, 'field': field, 'start': item['start'],
                          'end': item['end'], 'from': wrong,
                          'to': UNAMBIGUOUS_TYPOS[wrong], 'reason': item['reason'], 'certain': True})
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
    overlap_ratio = None
    machine_text = str(payload.get('machine_text') or '').strip()
    if machine_text:
        curr_joined = '\n'.join(v.strip() for v in fields.values() if v.strip())
        if curr_joined:
            overlap_ratio = round(difflib.SequenceMatcher(None, machine_text, curr_joined).ratio(), 4)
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
        'overlap_ratio': overlap_ratio,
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
