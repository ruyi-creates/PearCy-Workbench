"""T2V 真实作业表的语义表头识别与「待确认」判定。

设计约束（来自真机复核返修意见 §3.4）：
- 按列名语义识别，不把列号写成新一套硬编码；别名可维护。
- 4 个 v1 机标字段与 6 个 v2 人标字段各自独立，绝不把 v1 拼成/猜成六章。
- 无表头时不得靠「1 个视频 URL + 4 个 v1 + 6 个 v2」这类数量或固定列位硬猜：
  没有列名就无法确定每段文本属于哪个字段，返回 need_confirm 并保留完整输入。
- 不得默认进入 R2V；能可靠识别才进入 T2V。

本模块只做判定与列映射，不解析正文、不改动输入。
"""
import re

# 字段 -> 可替换别名（按优先级排序，带版本号的写法优先）。
# 别名按「规范化后精确相等」匹配，避免把长文本误当成列名。
ALIASES = {
    'raw_id': ('raw_id', 'rawid', '原始数据id', '原始数据编号'),
    'sample_id': ('数据id', '数据编号', '样本id', 'sample_id', '样本编号', '任务id',
                  '最终-切片', '最终-video', '最终切片', '最终video', '切片名', '视频名称', '名称'),
    'target': ('视频地址', '视频链接', '视频直链', 'clip_url', '目标视频地址', '目标视频链接',
               '目标视频', 'boss链接', 'boss地址', 'boss', '视频备用地址'),
    'caption_v2': ('captionv2', 'caption_v2', 'v2caption', '中文v2caption', '机标', '机标稿', '机标全文', '一稿'),
    'v1_style': ('风格特点v1', '风格特点', '画面风格v1', '风格v1'),
    'v1_summary': ('内容总结v1', '内容总结', '总结v1'),
    'v1_dynamic': ('动态描述v1', '动态描述', '运动描述v1'),
    'v1_static': ('静态描述v1', '静态描述', '静态画面v1'),
    'v2_tone': ('基调v2', '基调'),
    'v2_scene': ('场景v2', '场景'),
    'v2_subject': ('主体v2', '主体'),
    'v2_element': ('画面元素v2', '画面元素', '元素v2'),
    'v2_summary': ('总结v2', '正文总结v2', '描述总结v2'),
    'v2_instruction': ('自然指令v2', '自然指令', '指令v2'),
    'quality_opinion': ('质检意见', '质检意见v2', '审核意见', '复核意见'),
}

# 同一字段下多个合法别名同时出现时的优先级（高优先级优先且不触发冲突，如「最终-切片」优先于「名称」）。
_LOW_PRIORITY_ALIASES = {'名称', '视频名称', '视频备用地址'}

V1_FIELDS = ('v1_style', 'v1_summary', 'v1_dynamic', 'v1_static')
V2_FIELDS = ('v2_tone', 'v2_scene', 'v2_subject', 'v2_element',
             'v2_summary', 'v2_instruction')
SECTION_NAMES = {
    'v1_style': '风格特点', 'v1_summary': '内容总结',
    'v1_dynamic': '动态描述', 'v1_static': '静态描述',
    'v2_tone': '基调', 'v2_scene': '场景', 'v2_subject': '主体',
    'v2_element': '画面元素', 'v2_summary': '总结',
    'v2_instruction': '自然指令',
}

# 明确的 R2V / 旧 T2V 结构信号：命中这些就不应判为「新语义 T2V 表头」。
# 注意：「## 自然指令」在 T2V 的整篇 Caption V2 里同样存在，绝不能当作 R2V 专属标记。
_R2V_MARKERS = ('## 任务类型', '## 输入描述',
                'reference_image_', 'reference_video_', 'reference_audio_',
                'target_video_', '/references/', '/targets/')
_R2V_HEADER_TOKENS = ('参考图片', '参考视频', '参考音频', '参考素材', '素材数', '素材数量')
_OLD_T2V_HEADERS = ({'raw_id', 'sample_id', '有音轨', '视频地址', '视频备用地址'},
                    {'clip_url', 'caption_v2'})
EMBEDDED_LABEL_RE = re.compile(r'^\s*(?:##\s*)?((?:风格特点|内容总结|动态描述|静态描述|'
                               r'基调|场景|主体|画面元素|总结|自然指令)\s*v[12]?)\s*[:：]')


def normalize(cell):
    """列名规范化：去空白/BOM/全角空格，小写，去首尾冒号。"""
    value = (cell or '').replace('\ufeff', '').replace('\u3000', ' ')
    return re.sub(r'\s+', '', value).strip(':：').lower()


def _alias_index():
    index = {}
    for field, aliases in ALIASES.items():
        for alias in aliases:
            key = normalize(alias)
            # 带版本号的别名优先于不带版本号的简写；通用别名（名称/备用地址）优先级最低。
            if key in _LOW_PRIORITY_ALIASES:
                rank = -1
            elif re.search(r'v[12]$', key) or field == 'caption_v2':
                rank = 2
            else:
                rank = 1
            index.setdefault(key, []).append((rank, field))
    return {key: sorted(values, reverse=True) for key, values in index.items()}


_ALIAS_INDEX = _alias_index()


def _match_header_cell(cell):
    """把表头单元格解析为 (rank, field) 或 None。"""
    key = normalize(cell)
    if not key:
        return None
    hits = _ALIAS_INDEX.get(key)
    if hits:
        return hits[0]
    # 兼容带模型名前缀的整篇 T2V 机标表头，如「Gemini4 Argon Agentic｜中文 V2 Caption」。
    if 'caption' in key and 'v2' in key and len(key) <= 48:
        return (2, 'caption_v2')
    return None


def match_field(cell):
    """表头单元格 → 字段 key；不是字段列时返回 None。

    供「就地修正要保留哪些列」使用：只有可能被映射的列才值得保留原值。
    """
    hit = _match_header_cell(cell)
    return hit[1] if hit else None


def header_columns(row):
    """按列名语义返回字段 -> 列号；核心字段唯一命中才采用。

    多轮审核表常见多个「质检意见」（一审/二审/三审），这类重名质检列直接忽略，
    不触发歧义、不清空核心映射。返回 (columns, ambiguous)。
    """
    found = {}
    ranks = {}
    ambiguous = []
    ignored_dups = set()
    for index, cell in enumerate(row):
        hit = _match_header_cell(cell)
        if not hit:
            continue
        rank, field = hit
        if field in ignored_dups:
            continue
        if field in found and found[field] != index:
            if field == 'quality_opinion':
                found.pop(field, None)
                ranks.pop(field, None)
                ignored_dups.add(field)
                continue
            prev_rank = ranks.get(field, 0)
            if rank > prev_rank:
                found[field] = index
                ranks[field] = rank
                continue
            if rank < prev_rank:
                continue
            ambiguous.append(field)
        else:
            found[field] = index
            ranks[field] = rank
    if ambiguous:
        return {}, ambiguous
    return found, []


def _is_old_t2v_header(row):
    names = {normalize(cell) for cell in row}
    # 旧 7 列 TV2 表头（含 clip_url + caption_v2）或旧 T2AV 表头（含 raw_id/sample_id/有音轨/视频地址/视频备用地址）
    # 只有在没有独立六栏 v2 列时才走旧解析器；如果同时带 6 栏 v2 列则是新语义表。
    if names & _OLD_T2V_HEADERS[0] == _OLD_T2V_HEADERS[0]:
        return True
    if names >= _OLD_T2V_HEADERS[1] and not (names & {'基调v2', '场景v2', '主体v2', '自然指令v2'}):
        return True
    return False


def is_semantic_header(row):
    """语义表头必须同时具备：ID 字段 + 视频地址 + 至少一个机标/人标字段（排除旧 T2V 固定表头）。"""
    if _is_old_t2v_header(row):
        return False
    columns, ambiguous = header_columns(row)
    if ambiguous:
        return False
    has_id = 'raw_id' in columns or 'sample_id' in columns
    has_video = 'target' in columns
    has_field = any(key in columns for key in V1_FIELDS + V2_FIELDS + ('caption_v2',))
    return has_id and has_video and has_field


def _embedded_labels(row):
    """无表头时，只有单元格内的显式「字段名 v1/v2:」标签才算可靠语义信号。"""
    labels = {}
    for index, cell in enumerate(row):
        first = (cell or '').split('\n', 1)[0]
        match = EMBEDDED_LABEL_RE.match(first)
        if not match:
            continue
        label = normalize(match.group(1))
        for field, aliases in ALIASES.items():
            if any(normalize(alias) == label for alias in aliases):
                if field in labels and labels[field] != index:
                    return {}
                labels[field] = index
                break
    return labels


_VIDEO_URL_RE = re.compile(r'https?://[^\s<>"\']+\.(?:mp4|mov|mkv|webm|avi)(?:[?#][^\s]*)?', re.I)
_VIDEO_NAME_RE = re.compile(r'^[^\s/\\]{1,80}\.(?:mp4|mov|mkv|webm|avi)$', re.I)


def _caption_v2_six_col(row):
    """无表头 T2V 整篇机标 + 六栏人标高置信结构识别（如 boss + 最终切片 + Caption V2 + 6 栏 v2）。

    必须同时满足：
    1) 恰有 1 列视频 URL；
    2) 存在整篇六章机标列（含 ## 基调、## 场景、## 主体、## 自然指令，不含 ## 输入描述/## 任务类型）；
    3) 不依赖盲猜：紧邻机标右侧的 6 列具备明确章节特征（或为空待标注）。
    """
    url_cols = [i for i, cell in enumerate(row) if _VIDEO_URL_RE.search(str(cell or ''))]
    if len(url_cols) != 1:
        return {}
    cap_cols = [
        i for i, cell in enumerate(row)
        if '## 基调' in str(cell or '') and '## 自然指令' in str(cell or '')
        and '## 场景' in str(cell or '') and '## 主体' in str(cell or '')
        and '## 输入描述' not in str(cell or '') and '## 任务类型' not in str(cell or '')
    ]
    if len(cap_cols) != 1:
        return {}
    target_col = url_cols[0]
    cap_col = cap_cols[0]
    # 样本 ID：优先取紧邻视频列的 .mp4/.mov 文件名（如 目中无人2.mp4 / 汪汪队立大功-01.mp4），
    # 其次取机标列之前最短的非空标识列。
    id_col = None
    for i in range(cap_col):
        val = str(row[i] or '').strip()
        if _VIDEO_NAME_RE.fullmatch(val):
            id_col = i
            break
    if id_col is None:
        for i in range(cap_col):
            val = str(row[i] or '').strip()
            if val and '://' not in val and '\n' not in val and len(val) <= 60:
                id_col = i
                break
    if id_col is None:
        return {}
    columns = {'target': target_col, 'sample_id': id_col, 'caption_v2': cap_col}
    # 核对机标右侧紧邻的 6 列是否为独立六栏人标（必须至少 2 项强章节特征命中，
    # 避免抢走旧 7 列 TV2 / T2AV 无表头数据行）。
    if cap_col + 6 >= len(row):
        return {}
    six = [str(row[cap_col + 1 + k] or '').strip() for k in range(6)]
    cues = 0
    if '<场景' in six[1]:
        cues += 1
    if '<主体' in six[2]:
        cues += 1
    if six[3] in ('无', '无。') or '遮幅' in six[3] or '水印' in six[3] or '字幕' in six[3]:
        cues += 1
    if re.search(r'(?:0-\d+秒|第\d+秒)', six[5]):
        cues += 1
    if cues < 2:
        return {}
    for offset, field in enumerate(V2_FIELDS, 1):
        columns[field] = cap_col + offset
    return columns


def analyze(rows):
    """判定输入属于哪种 T2V 形态。

    返回 dict，kind 取值：
      header        —— 有语义表头（或高置信整篇机标+六栏结构），columns 可用，可靠进入 T2V。
      need_confirm  —— 疑似 T2V 但缺少可靠列名，必须保留输入并让用户确认。
      not_t2v       —— 明确的 R2V / 旧 T2V 结构，应交回原流程。
    """
    rows = [row for row in rows if row and any((c or '').strip() for c in row)]
    if not rows:
        return {'kind': 'not_t2v', 'reason': '输入为空'}

    # 旧表头交给原解析器，不走新语义流程。
    for row in rows:
        if _is_old_t2v_header(row):
            return {'kind': 'not_t2v', 'reason': '命中既有 T2V 表头，走原解析器'}

    for row in rows:
        if is_semantic_header(row):
            columns, _ = header_columns(row)
            has_v2 = any(key in columns for key in V2_FIELDS)
            return {
                'kind': 'header', 'columns': columns,
                'mode': 'quality' if has_v2 else 'annotate',
                'reason': ('按列名语义识别：%d 个一稿、%d 个二稿；进入%s工作模式。'
                           % (sum(k in columns for k in V1_FIELDS + ('caption_v2',)),
                              sum(k in columns for k in V2_FIELDS),
                              '质检' if has_v2 else '标注')),
            }
    # 旧 TV2 无表头 7 列数据行（第6列视频 URL、第7列 caption_v2 六章节）
    # 由原 detect_layout 的 _looks_like_tv2 识别；这里必须放行，不能被待确认拦住。
    for row in rows:
        if len(row) >= 7 and '://' in row[5] and (
                not row[6].strip() or
                re.search(r'##\s*(?:%s)' % '|'.join(SECTION_NAMES.values()), row[6])):
            return {'kind': 'not_t2v', 'reason': '命中既有 TV2 无表头 7 列结构，走原解析器'}
        # 旧 T2AV 无表头结构（第 3 列为音轨标记，第 4 或 5 列为视频 URL）交回原解析器。
        if len(row) >= 5 and re.fullmatch(r'(?:是|否|有|无|yes|no|true|false|[01])?', (row[2] or '').strip(), re.I) and (
                '://' in (row[3] or '') or '://' in (row[4] or '')):
            return {'kind': 'not_t2v', 'reason': '命中既有 T2AV 无表头结构，走原解析器'}

    # 任意一行命中 R2V 强信号（含表头关键词或数据行三块标记），整批直接交回 R2V，
    # 避免把带表头的 R2V 表头行误当成「无表头 T2V 数据行」拦截。
    has_r2v = any(
        any(m in (cell or '') for cell in row for m in _R2V_MARKERS)
        or any(tok in (cell or '') for cell in row for tok in _R2V_HEADER_TOKENS)
        for row in rows
    )
    if has_r2v:
        return {'kind': 'not_t2v', 'reason': '命中 R2V 结构，走 R2V 主流程'}

    data = rows

    # 无表头：先认单元格内嵌的显式字段名标签。
    embedded = _embedded_labels(data[0])
    if embedded:
        has_v2 = any(key in embedded for key in V2_FIELDS)
        return {
            'kind': 'header', 'columns': embedded, 'embedded': True,
            'mode': 'quality' if has_v2 else 'annotate',
            'reason': ('无独立表头，但单元格内含显式字段标签；按标签识别。'),
        }

    # 无表头整篇 Caption V2 + 右侧六栏人标高置信结构（T2V 真实质检/标注表）。
    cap_cols = _caption_v2_six_col(data[0])
    if cap_cols:
        has_v2 = any(key in cap_cols for key in V2_FIELDS)
        return {
            'kind': 'header', 'columns': cap_cols, 'embedded': True,
            'mode': 'quality' if has_v2 else 'annotate',
            'reason': '按整篇一稿（Caption V2）与紧邻六栏结构自动识别为 T2V 任务。',
        }

    # 没有可靠语义信号：不猜字段身份，也不生成 0 视频的 R2V 任务。
    return {
        'kind': 'need_confirm',
        'reason': ('未识别到列名，无法只用文本数量或列位判断 v1/v2 各字段身份。'
                   '请确认「数据ID / 视频地址 / 4 个 v1 / 6 个 v2 / 质检意见」分别对应哪一列，'
                   '或直接复制含表头的原表；在确认前不会生成任务，也不会进入 R2V。'),
        'evidence': {
            'columns': len(data[0]),
            'video_url_cells': [i for i, cell in enumerate(data[0])
                                if 'http://' in cell or 'https://' in cell],
        },
    }


def field_definitions():
    """前端确认弹窗要用的字段清单，由 ALIASES / SECTION_NAMES 生成。

    只此一份：字段 key、中文名、分组、是否必填都在这里定，避免前端再写一套
    顺序和 key 造成前后端漂移。必填口径与 confirm_columns() 的校验保持一致：
    视频地址必须有一个；ID 是 raw_id / sample_id 二选一；v1 / v2 可留空
    （有机标无人标、只有机标的批次都合法）。
    """
    fields = [
        {'key': 'raw_id', 'label': '原始数据ID', 'group': 'identity',
         'required': False, 'required_any': 'identity'},
        {'key': 'sample_id', 'label': '数据ID / 样本ID', 'group': 'identity',
         'required': False, 'required_any': 'identity'},
        {'key': 'target', 'label': '视频地址', 'group': 'target', 'required': True},
    ]
    for key in V1_FIELDS:
        fields.append({'key': key, 'label': SECTION_NAMES[key], 'group': 'v1',
                       'required': False})
    for key in V2_FIELDS:
        fields.append({'key': key, 'label': SECTION_NAMES[key], 'group': 'v2',
                       'required': False})
    fields.append({'key': 'quality_opinion', 'label': '质检意见', 'group': 'quality',
                   'required': False})
    return fields


def missing_fields(columns):
    """按已选映射列出「该选却没选」的字段名，供弹窗明确提示而不是静默漏列。

    只报两类：没有任何 ID；一个 v1、v2 都没选。视频地址缺失由 confirm_columns
    直接拦（它是硬错误），这里不重复。
    """
    chosen = set(columns or {})
    missing = []
    if not chosen & {'raw_id', 'sample_id'}:
        missing.append('原始数据ID / 数据ID（二者选一）')
    if not chosen & set(V1_FIELDS) and not chosen & set(V2_FIELDS) and 'caption_v2' not in chosen:
        missing.append('至少一个一稿或二稿文稿列')
    return missing


def confirm_columns(header_row, selected):
    """用户显式确认的列映射 -> 语义列字典；未选字段按表头/默认顺序留空。

    selected: {field: 列号(int)}，只接受非负整数列号。校验视频列恰好一个、
    至少一个 ID、至少一个 v1/v2 字段，且列号互不重复。
    """
    columns = {}
    for field, value in (selected or {}).items():
        if field not in ALIASES:
            continue
        try:
            index = int(value)
        except (TypeError, ValueError):
            continue
        if index < 0:
            continue
        if index in columns.values():
            raise ValueError('列映射重复：同一个列不能分配给多个字段。')
        columns[field] = index
    if 'target' not in columns:
        raise ValueError('必须指定「视频地址」所在列。')
    if 'raw_id' not in columns and 'sample_id' not in columns:
        raise ValueError('必须指定「数据ID / 样本ID」所在列。')
    if not any(key in columns for key in V1_FIELDS + V2_FIELDS + ('caption_v2',)):
        raise ValueError('至少要指定一个一稿或二稿字段列。')
    return columns


def build_layout(columns, rows, embedded=False):
    """按语义列映射构造 layout（列位来自表头，不写死）。

    最小列数只由「必需列」决定（样本ID / 原始ID / 视频地址），不取全表最右列位：
    同一批数据里，标注组（有机标无人标）的 v2 六栏与质检意见整列为空，飞书导出
    这类行会把尾部空列整体裁掉，实际只剩 7 列。若按最右列（质检意见，第 20 列）
    要求整行长度，这批任务会被判「列数不足」而整批导入失败——这正是
    「标注组无法导入、质检组能导入」的真因。可选列缺列时由 semantic_cell
    按空串处理，不需要列位存在。
    """
    # 最小列数只由「视频地址」这一真正必填列决定。
    # 两个 ID 是二选一：若把未使用的那个 ID 的列位也算进来，它恰好排在末尾、
    # 该行为空又被飞书裁掉时，整行会被误判「列数不足」——用户明明已给出有效 ID。
    # 行级二选一由 id_columns 表达，见 _row_identifier()。
    target_col = columns.get('target')
    min_col = target_col + 1 if isinstance(target_col, int) else 0
    id_columns = []
    for key in ('sample_id', 'raw_id'):
        index = columns.get(key)
        if isinstance(index, int) and index not in id_columns:
            id_columns.append(index)
    layout = {
        'id': 'T2V 语义表头（列名映射）' if not embedded else 'T2V 内嵌字段标签',
        'key': 't2v_semantic',
        'sample_id': id_columns[0] if id_columns else None,
        'id_columns': id_columns,
        'task_type': None, 'source_pool': None, 'duration': None, 'count': None,
        'image': None, 'audio': None, 'video': None,
        'target': columns.get('target'), 'backup': None,
        'instruction': None, 'annotation': columns.get('caption_v2'), 'caption': None,
        'raw_id': columns.get('raw_id'), 'audio_track': None,
        'title': None, 'content_type': None, 'broadcast': None, 'style': None,
        'semantic': dict(columns),
        'quality_opinion': columns.get('quality_opinion'),
        'min_cols': min_col,
        'embedded': bool(embedded),
    }
    return layout
