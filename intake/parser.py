"""表格容器解析：从用户粘贴的文本中提取允许字段。

规则（来自 01_制作与验收交接.md 第 7/9 节 + 2026-10-26 返修）：
- TSV 优先，用标准 csv 解析器处理制表符、双引号转义与多行单元格；
- 列布局以「URL 落在哪些列 + 计数列 + 机标列特征」检测，支持两种已验证布局；
- 只从布局指定的素材列提取 URL，不从原始指令、机标、备注全文扫链接；
- 只保留 样本ID/任务类型/素材数量/原始指令/机标 与素材链接；机判、机型、
  命中原文、人工字段、质检字段一律不进入任何输出；
- 回扫模式额外允许带入用户指定的「已有 caption」列，按表头或显式映射识别，
  不得永久写死某个列号；
- 单元格值逐字保留（制表符、引号、竖线、尖括号、反斜线、空行）。
"""

import csv
import io
import re
from collections import Counter
from urllib.parse import urlsplit,parse_qs

from . import identity
from .model import (ROLE_AUDIO, ROLE_CAPTION, ROLE_IMAGE, ROLE_TARGET, ROLE_VIDEO,
                    IntakeError)

_URL_RE = re.compile(r'https?://[^\s<>"\'\u200b\)\]，。；、]+')
_MD_LINK_RE = re.compile(r'\]\(\s*(https?://[^)\s]+)\s*\)')
_HEADER_KEYWORDS = ('样本', '任务类型', '来源池', '参考图片链接', '原始指令', '机标', '目标视频链接')
_SAMPLE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{2,}$')
_NUM_IN_NAME_RE = re.compile(r'_(\d+)(?=\.[^.]*$)')
_COUNT_RE = re.compile(r'^\d+\s*/\s*\d+\s*/\s*\d+$')
_CAPTION_HEADER_KEYWORDS = ('已有', '成稿', '待复核', '复核', '归稿', '返回稿', '旧稿',
                            'caption', '已标注', '上一版', '旧版本')

ROLE_NAME_IN_FILE = {
    ROLE_IMAGE: 'reference_image',
    ROLE_AUDIO: 'reference_audio',
    ROLE_VIDEO: 'reference_video',
    ROLE_TARGET: 'target_video',
}

# ---------------------------------------------------------------------------
# 列布局档案（零基索引）。
# A:N 布局来自 2026-10-25 交接文档第 7 节（四题 TSV 验证使用）。
# 无时长列布局来自 2026-10-25 用户新增批次（行76/77）：没有「时长」列，
# 素材数量后直接是 4 个素材列，原始指令/机标左移一列，其后是人工与质检列。
# ---------------------------------------------------------------------------
LAYOUT_AN = {
    'id': 'A:N（已验证布局）',
    'key': 'an',
    'sample_id': 0, 'task_type': 1, 'source_pool': 2, 'duration': 3, 'count': 4,
    'image': 5, 'audio': 6, 'video': 7, 'target': 8,
    'instruction': 12, 'annotation': 13,
    'ignored_from': 9,   # J 起默认不导出
}
LAYOUT_NO_DURATION = {
    'id': '无时长列布局（2026-10-25 新批次）',
    'key': 'no_duration',
    'sample_id': 0, 'task_type': 1, 'source_pool': 2, 'duration': None, 'count': 3,
    'image': 4, 'audio': 5, 'video': 6, 'target': 7,
    'instruction': 11, 'annotation': 12,
    'ignored_from': 8,   # 机判/机型/命中原文起默认不导出
}
LAYOUT_GEN_WIDE = {**LAYOUT_NO_DURATION, 'id':'GEN扩展列布局（GEN-075实测）', 'key':'gen_wide', 'instruction':12, 'annotation':25}

LAYOUT_R2V_REVIEW = {**LAYOUT_NO_DURATION, 'id':'R2V 专项（Z机标 / AA成稿）',
    'key':'r2v_review', 'instruction':None, 'annotation':25, 'caption':26}

# 项目模板使用 t2v-template 这类派生 key。判断 T2V 时必须认前缀，
# 否则模板导入会落到 R2V：六字段不拆、项目类型错误、视频按参考素材处理。
def is_t2v_layout(layout):
    key = str((layout or {}).get('key') or '')
    return key in ('tv2', 't2av', 't2v_semantic') or key.startswith('t2v-')

# ---------------------------------------------------------------------------
# T2V / TV2 整行定序（2026-11 新增，v4.5.1 按作业表实测修正）。
# 原表 A~G 共 7 列：0 样本ID / 1 片名 / 2 内容类型 / 3 播出形态 / 4 风格 /
#            5 clip_url（目标视频直链）/ 6 caption_v2（机标，六章节整段）。
# 原表 H~M 为核对稿六列：基调v2/场景v2/主体v2/画面元素v2/总结v2/自然指令v2，
#            由人工核对机标后填写，属于「产出」而非「输入」，解析时不导入。
# 差异：没有 0/1/0 计数列、没有参考素材（只有 1 个目标视频）、没有原始指令列；
#       G 列 caption_v2 是机标原文，进 machine_annotation，绝不当作已有稿。
# ---------------------------------------------------------------------------
LAYOUT_TV2 = {
    'id': 'T2V布局（TV2 整行定序 7 列）',
    'key': 'tv2',
    'sample_id': 0, 'task_type': 1, 'source_pool': 2,
    'duration': None, 'count': None,
    'image': None, 'audio': None, 'video': None, 'target': 5,
    'instruction': None, 'annotation': 6,
    'caption': None,
    'title': 1, 'content_type': 2, 'broadcast': 3, 'style': 4,
    'ignored_from': 7,
}
TV2_SECTIONS = ('基调', '场景', '主体', '画面元素', '总结', '自然指令')
TV2_COLUMN_NAMES = ('基调v2', '场景v2', '主体v2', '画面元素v2', '总结v2', '自然指令v2')
LAYOUT_T2AV = {
    **LAYOUT_TV2, 'id': 'T2V布局（raw_id / sample_id / 视频地址）',
    'key': 't2av', 'sample_id': 1, 'task_type': None, 'source_pool': None,
    'target': 3, 'backup': 4, 'annotation': None, 'raw_id': 0, 'audio_track': 2,
    'title': None, 'content_type': None, 'broadcast': None, 'style': None,
    'output_start': 'F', 'min_cols': 5,
}
_TV2_SECTION_RE = re.compile(r'^\s*##\s*(\S.*?)\s*$')


def split_tv2_sections(text):
    """把 caption_v2 机标原文按 ## 章节拆成六栏预填稿，逐字不改写。

    - 六个固定章节恒定存在（顺序与飞书 H~M 一致），空章节保留为空字符串，
      绝不因为「## 画面元素」后面紧跟「## 总结」就少一栏导致回填错位；
    - 章节内部空行、缩进、尖括号、引号原样保留；仅去掉章节首尾多余空行；
    - 第一个 ## 之前的前置文本、以及不属于六章的额外章节，分别收进
      prefix / extras，只提示不丢弃，避免机标里的字节被静默吞掉。
    """
    source = (text or '').replace('\r\n', '\n').replace('\r', '\n')
    sections = {name: '' for name in TV2_SECTIONS}
    prefix_lines, extras, duplicates = [], [], []
    found = {name: False for name in TV2_SECTIONS}
    current = None
    bucket = None
    for line in source.split('\n'):
        match = _TV2_SECTION_RE.match(line)
        if match:
            title = _section_name(match.group(1))
            if title in sections:
                current = title
                if found[title]:
                    if title not in duplicates:
                        duplicates.append(title)
                    bucket = sections[title]
                    bucket.append('')
                else:
                    found[title] = True
                    bucket = []
                    sections[title] = bucket
            else:
                current = title
                bucket = []
                extras.append([title, bucket])
            continue
        if current is None:
            prefix_lines.append(line)
        else:
            bucket.append(line)
    prefix = '\n'.join(prefix_lines).strip('\n')
    for name in TV2_SECTIONS:
        value = sections[name]
        if isinstance(value, list):
            sections[name] = '\n'.join(value).strip('\n')
    packed_extras = [(title, '\n'.join(lines).strip('\n')) for title, lines in extras]
    missing = [name for name in TV2_SECTIONS if not found[name]]
    return {
        'sections': sections,
        'prefix': prefix,
        'extras': packed_extras,
        'missing': missing,
        'duplicates': duplicates,
        'source': source,
    }


def tv2_row_tsv(sections):
    """单行六列 TSV（无表头、无样本ID），供选中飞书 H2 后直接粘贴对齐 H:M。

    含制表符、换行、双引号的单元格按标准 CSV 引号规则包裹，保证多行正文
    落进同一个单元格而不是被切成多行记录。
    """
    return encode_tsv_row((sections or {}).get(name, '') for name in TV2_SECTIONS)


def encode_tsv_row(cells):
    """Encode one spreadsheet row, preserving multiline and quoted cells."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter='\t', lineterminator='\n',
                        quoting=csv.QUOTE_MINIMAL)
    writer.writerow(cells)
    return buf.getvalue().removesuffix('\n')


LAYOUTS = {'r2v_review':LAYOUT_R2V_REVIEW, 'an': LAYOUT_AN, 'no_duration': LAYOUT_NO_DURATION,
           'gen_wide': LAYOUT_GEN_WIDE, 'tv2': LAYOUT_TV2, 't2av': LAYOUT_T2AV}
LAYOUT_CHOICES = [('auto', '自动检测（推荐）'), ('an', LAYOUT_AN['id']),
                  ('no_duration', LAYOUT_NO_DURATION['id']),
                  ('gen_wide', LAYOUT_GEN_WIDE['id']), ('tv2', LAYOUT_TV2['id']),
                  ('t2av', LAYOUT_T2AV['id'])]


def _looks_like_header(row):
    hits = sum(1 for cell in row if any(k in cell for k in _HEADER_KEYWORDS))
    return hits >= 3


def _section_name(title):
    title = title.strip().rstrip('：:').strip()
    return re.sub(r'\s*v2$', '', title, flags=re.I)


def _t2v_header(row):
    """仅按明确列名识别表头，数据行中的关键词不参与。"""
    names = [cell.strip().lstrip('\ufeff').strip().lower() for cell in row]
    if names[:5] == ['raw_id', 'sample_id', '有音轨', '视频地址', '视频备用地址']:
        machine_names = {'caption_v2', 'machine_caption', '机标', '机标稿',
                         '机标原文', '原始机标', '机器标注', '机器生成caption', '机标caption'}
        candidates = [i for i, name in enumerate(names[11:], 11) if name in machine_names]
        return {**LAYOUT_T2AV, 'annotation': candidates[0] if len(candidates) == 1 else None}
    if (len(names) >= 7 and names[0] in {'样本id', 'sample_id', '样本编号'}
            and names[5:7] == ['clip_url', 'caption_v2']):
        return LAYOUT_TV2
    return None


def _looks_like_t2av(row):
    return (len(row) >= 5 and _SAMPLE_ID_RE.fullmatch(row[1].strip())
            and row[2].strip().lower() in {'', '是', '否', '有', '无', 'yes', 'no', 'true', 'false', '1', '0'}
            and any(_URL_RE.search(value) for value in row[3:5])
            and not any(_COUNT_RE.fullmatch(value.strip()) for value in row[3:5]))


def _looks_like_tv2(row):
    """TV2 任务行：7 列定序 + ID 形态 + 第6列视频URL + 第7列六章节描述。"""
    if len(row) < 7:
        return False
    if not _SAMPLE_ID_RE.fullmatch(row[0].strip()):
        return False
    if not _URL_RE.search(row[5]):
        return False
    if any(_COUNT_RE.fullmatch(value.strip()) for value in row[3:5]):
        return False
    body = row[6]
    return not body.strip() or len(split_tv2_sections(body)['missing']) < len(TV2_SECTIONS)


def _split_rows_tsv(text):
    """把粘贴内容切成逻辑行（一条任务一行）。

    先交给 csv.reader：带引号包裹的单元格（内含换行/制表符/双引号）它能
    正确处理，这是 2026-10-25 新批次的真实形态。

    但飞书单元格里多个链接常常是**裸换行**分隔（不带引号），csv.reader 会把
    一条任务拆成多行，导致列布局误判、素材丢失。因此在 csv 结果上再做一次
    续行合并，判据（满足其一即视为上一行的续行）：
      1. 首列是 http(s):// 链接 —— 素材链接列被换行截断（最高频）；
      2. 去掉尾部空字段后不超过 2 列 —— 指令/机标等文本列内含换行。
    （独立任务行首列必然是样本ID，去掉尾部空列后仍有四五列以上，不会误并。）
    合并方式：把续行首格拼进上一行末格（换行连接），其余格顺接——
    这样引号单元格与裸换行单元格都能还原成同一条逻辑行。
    """
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    rows = list(csv.reader(io.StringIO(text, newline=''), delimiter='\t'))
    if len(rows) <= 1:
        return rows

    def _effective_len(row):
        n = len(row)
        while n > 0 and not row[n - 1].strip():
            n -= 1
        return n

    merged = []
    for row in rows:
        if merged and row:
            prev = merged[-1]
            first = row[0].lstrip().lower()
            prev_tail_has_url = bool(_URL_RE.search(prev[-1])) if prev else False
            is_new_url_first_row = (
                first.startswith(('http://', 'https://'))
                and len(row) >= 6 and len(prev) >= 6
                and not prev_tail_has_url
                and len(row) >= len(prev) - 4
            )
            looks_cont = (
                (first.startswith(('http://', 'https://')) and not is_new_url_first_row)
                or _effective_len(row) <= 2
            )
            if looks_cont and prev:
                prev[-1] = prev[-1] + '\n' + row[0]
                prev.extend(row[1:])
                continue
        merged.append(list(row))
    return merged


def _parse_markdown_table(text):
    """把 Markdown 表格容器还原为行列表（容器级解码，非逐字节保真）。"""
    rows = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith('|'):
            continue
        if re.fullmatch(r'\|?[\s:\-|]+\|?', line):  # 分隔行
            continue
        cells, buf, escaped = [], '', False
        for ch in line:
            if escaped:
                buf += ch
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '|':
                cells.append(buf)
                buf = ''
            else:
                buf += ch
        cells.append(buf)
        if cells and not cells[0].strip():
            cells = cells[1:]
        if cells and not cells[-1].strip():
            cells = cells[:-1]
        rows.append([c.replace('<br>', '\n').replace('<BR>', '\n') for c in cells])
    return rows


def _is_markdown_table(text):
    pipe_lines = [l for l in text.splitlines() if l.strip().startswith('|') and l.count('|') >= 2]
    return len(pipe_lines) >= 2 or any(re.match(r'^\s*\|\s*[A-Za-z0-9][A-Za-z0-9._-]{2,}\s*\|',line) and line.count('|')>=9 for line in pipe_lines)


def _extract_urls(cell):
    """从素材列单元格提取 URL：支持多行与 Markdown 链接，保序去重。"""
    urls, seen, dropped = [], set(), []
    candidates = _MD_LINK_RE.findall(cell)
    rest = _MD_LINK_RE.sub(' ', cell)
    candidates += _URL_RE.findall(rest)
    for url in candidates:
        url = url.strip().rstrip('.,;，。；、')
        if not url:
            continue
        if url not in seen:
            seen.add(url)
            urls.append(url)
        else:
            dropped.append(url)
    return urls, dropped


def _t2v_video_urls(cell):
    # A wrapped URL can be joined only if there is exactly one URL start.
    # Distinct HTTP links must remain distinct so the caller can flag ambiguity.
    text = cell.strip()
    if (re.match(r'^https?://', text) and not _MD_LINK_RE.search(text)
            and len(re.findall(r'https?://', text)) == 1
            and '\n' in text and text.isascii()):
        text = re.sub(r'\s+', '', text)
    return _extract_urls(text)


def _basename(url):
    parsed=urlsplit(url)
    filename=parse_qs(parsed.query).get('filename',[''])[0]
    if filename:
        return filename.replace('\\','/').rsplit('/',1)[-1] or 'unnamed'
    path = parsed.path
    name = path.rstrip('/').rsplit('/', 1)[-1] if path else ''
    return name or 'unnamed'


def _number_from_filename(filename):
    m = _NUM_IN_NAME_RE.search(filename)
    return int(m.group(1)) if m else None


def _parse_declared_counts(raw):
    """素材数量 '图/视频/音频'，如 3/1/0。"""
    if not raw or not raw.strip():
        return None
    nums = re.findall(r'\d+', raw)
    if len(nums) < 3:
        return None
    return {'image': int(nums[0]), 'video': int(nums[1]), 'audio': int(nums[2])}


# ---------------------------------------------------------------------------
# 布局检测
# ---------------------------------------------------------------------------
def _url_columns(rows, limit):
    """在 [0, limit) 列范围内找含 http(s) 链接的列（指令/机标正文里的 URL 不参与）。"""
    cols = set()
    for row in rows:
        for i, cell in enumerate(row[:limit]):
            if 'http://' in cell or 'https://' in cell:
                cols.add(i)
    return cols


def _layout_matches(layout, rows):
    """布局评分：返回 None（不匹配）或分数（越高越可信）。"""
    url_cols = _url_columns(rows, layout['instruction'])
    url_slots = {layout['image'], layout['audio'], layout['video'], layout['target']}
    if url_cols and not url_cols <= url_slots:
        return None
    ok = 0
    for row in rows:
        if len(row) > layout['count'] and _COUNT_RE.match(row[layout['count']].strip()):
            ok += 1
    if ok < max(1, (len(rows) + 1) // 2):
        return None
    score = 1
    if layout['target'] in url_cols:
        score += 2
    ann_total = ann_ok = 0
    for row in rows:
        if len(row) > layout['annotation'] and row[layout['annotation']].strip():
            ann_total += 1
            if '##' in row[layout['annotation']]:
                ann_ok += 1
    if ann_total and ann_ok >= (ann_total + 1) // 2:
        score += 1
    return score


def detect_content_layout(rows):
    """按文件名 t/ref 角色识别构造布局，独立于列顺序（规格 §3.1）。

    固定列布局（A:N / 无时长列）全部匹配失败时兜底：只要每条任务行都能由
    named_media 可靠识别出「恰好 1 个目标视频」，就按内容构造布局，不再死磕列号。

    角色规则（用户口径）：目标视频恒 1 条（文件名 target_video / t 开头），
    其余视频一律按参考素材处理（reference_video / ref 后缀）。素材列位不写死，
    _build_task 内部本就优先用 named_media 覆盖列号，故此处 image/audio/video/
    target 留空即可，只补齐 sample_id 与机标列位。

    返回 layout dict 或 None（任一行无法可靠识别时不猜，交回上层报错）。
    """
    from .r2v_core import _is_manuscript
    data = [row for row in rows if row and not _looks_like_header(row)]
    if not data:
        return None
    # 样本 ID 列：首行第一个「非 URL 且形态像 ID」的列。
    id_col = None
    for index, value in enumerate(data[0]):
        stripped = value.strip()
        if stripped and not stripped.lower().startswith('http') \
                and _SAMPLE_ID_RE.fullmatch(stripped):
            id_col = index
            break
    if id_col is None:
        return None
    # 文稿候选列：每行都要有至少一列达到可靠文稿阈值，否则无法可靠建任务。
    machine_cols = []
    annotated_cols = []
    for row in data:
        cols = [i for i, cell in enumerate(row) if _is_manuscript(cell)]
        if not cols:
            return None
        machine_cols.append(cols[0])   # R2V 口径：机标在前
        annotated_cols.append(cols[-1])  # 人标在后
    # 机标/人标列位在批内必须一致，否则无法确定归属。
    machine_col = machine_cols[0]
    annotated_col = annotated_cols[0]
    if any(c != machine_col for c in machine_cols) \
            or any(c != annotated_col for c in annotated_cols):
        return None
    # 每行必须都能可靠识别出恰好 1 个目标视频。
    for row in data:
        if len(row) <= id_col or named_media(row) is None:
            return None
    layout = {
        'id': '内容识别布局（按 t/ref 文件名角色，独立于列顺序）',
        'key': 'r2v_content',
        'sample_id': id_col,
        'task_type': None, 'source_pool': None, 'duration': None, 'count': None,
        'image': None, 'audio': None, 'video': None, 'target': None,
        'instruction': None,
        'annotation': machine_col,
        'ignored_from': None,
        'content_detected': True,
    }
    # R2V 双文稿：机标在前、人标在后且是不同列时，标注原稿指向人标列。
    if annotated_col != machine_col:
        layout['caption'] = annotated_col
        layout['annotated_col'] = annotated_col
    return layout


def detect_layout(rows):
    """返回 (layout, error)。layout 为 None 时 error 说明原因。"""
    # 真实 T2V 作业表（4 v1 机标 + 6 v2 人标）优先按列名语义识别；
    # 老表头仍走下面的旧逻辑，两者互不覆盖。
    from . import t2v_semantic
    semantic = t2v_semantic.analyze(rows)
    if semantic['kind'] == 'header':
        layout = t2v_semantic.build_layout(semantic['columns'], rows,
                                           embedded=semantic.get('embedded', False))
        layout['mode'] = semantic['mode']
        return layout, None
    if semantic['kind'] == 'need_confirm':
        return None, 'T2V_NEED_CONFIRM：' + semantic['reason']

    headers = [header for row in rows if (header := _t2v_header(row))]
    if headers:
        if any(header != headers[0] for header in headers[1:]):
            return None, '复制内容包含不同 T2V 表头，请按原表分批导入。'
        return headers[0], None
    data = [row for row in rows if row and not _looks_like_header(row)]
    if data and all(_looks_like_t2av(row) for row in data):
        return LAYOUT_T2AV, None
    # T2V 优先：整行 7 列、无计数列，必须在按计数评分的旧布局之前裁决，
    # 否则会落入「素材链接列与已知布局都不符」而误报。
    if data and all(_looks_like_tv2(row) for row in data):
        return LAYOUT_TV2, None
    if data and all(len(row)>25 and re.fullmatch(r'GEN-[A-Za-z0-9_-]+',row[0].strip()) and all(marker in row[25] for marker in ('## 任务类型','## 输入描述','## 自然指令')) for row in data):
        if _layout_matches(LAYOUT_GEN_WIDE,rows) is not None:return LAYOUT_GEN_WIDE,None
    if data and all(len(row)>25 and all(marker in row[25] for marker in ('## 任务类型','## 输入描述','## 自然指令')) for row in data):
        if _layout_matches(LAYOUT_R2V_REVIEW, rows) is not None:return LAYOUT_R2V_REVIEW,None
    scored = []
    for lay in (LAYOUT_AN, LAYOUT_NO_DURATION):
        score = _layout_matches(lay, rows)
        if score is not None:
            scored.append((score, lay))
    if not scored:
        return None, ('素材链接列与已知布局（A:N：第6–9列；无时长列：第5–8列）都不符。')
    best = max(s for s, _ in scored)
    winners = [lay for s, lay in scored if s == best]
    if len(winners) == 1:
        return winners[0], None
    return None, '多个布局同时匹配，请手动选择列布局。'


def detect_caption_col(rows, layout, explicit=None):
    """回扫模式识别已有 caption 列。

    explicit: 用户显式指定的列索引（优先）。
    无显式且有表头：在素材列之后寻找含 caption 关键词的表头列；
      恰一个 → 返回该列；多个/歧义 → 抛出 IntakeError（携带候选列供 UI 选择）；
      零个 → 抛出 IntakeError（提示无表头或歧义，需显式映射）。
    无表头且未显式指定 → 抛出 IntakeError（需显式映射）。
    """
    if explicit is not None:
        return explicit, None
    header = None
    for row in rows:
        if _looks_like_header(row):
            header = row
            break
    if header is None:
        raise IntakeError(
            '回扫模式未能从表头自动识别「已有caption」列，且未指定映射。'
            '请提供该列的编号（从样本ID列起为第1列），或在普通模式下收取。')
    base_cols = {layout['sample_id'], layout['task_type'], layout['count'],
                 layout['image'], layout['audio'], layout['video'],
                 layout['target'], layout['instruction'], layout['annotation']}
    candidates = []
    for i, cell in enumerate(header):
        if i in base_cols:
            continue
        low = cell.lower()
        if any(k.lower() in low for k in _CAPTION_HEADER_KEYWORDS):
            candidates.append((i, cell.strip()))
    if len(candidates) == 1:
        return candidates[0][0], None
    if not candidates:
        raise IntakeError(
            '回扫模式：表头中没有识别到「已有caption」相关列（关键词如 已有/成稿/待复核）。'
            '请确认该列存在，或在设置中显式指定其列号。')
    raise IntakeError(
        '回扫模式：表头中匹配到多个可能的 caption 列（%s），存在歧义，请显式指定。'
        % '、'.join('%d:%s' % (i + 1, name) for i, name in candidates))


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def parse_table_text(text, source_name='粘贴输入', layout='auto', mode='normal',
                     caption_col=None, remember=True, semantic_columns=None):
    """解析用户粘贴，返回 (tasks, notes)。

    layout: 'auto' | 'an' | 'no_duration'
    mode:   'normal' | 'rescan'
    caption_col: 回扫模式显式指定的 caption 列索引（0 基），None 表示自动。
    semantic_columns: 无表头时用户显式确认的 T2V 语义列映射 {field: col}。
    整批无法安全解析时抛 IntakeError；单题问题记入该题 issues，不拖垮其他题。
    """
    if not text or not text.strip():
        raise IntakeError('输入为空，请从飞书原表复制任务行后粘贴。')

    markdown_mode = _is_markdown_table(text)
    if not markdown_mode:
        from .flat_paste import recover
        recovered=recover(text,source_name,mode)
        if recovered is not None:return recovered
    if markdown_mode:
        rows = _parse_markdown_table(text)
    else:
        rows = _split_rows_tsv(text)
    rows = [r for r in rows if any(c.strip() for c in r)]

    if semantic_columns:
        from . import t2v_semantic
        columns = t2v_semantic.confirm_columns(None, semantic_columns)
        chosen = t2v_semantic.build_layout(columns, rows)
        chosen['mode'] = 'quality' if any(k in columns for k in t2v_semantic.V2_FIELDS) else 'annotate'
        # 来源坐标要如实区分「表头认出来的」与「用户手工确认的」。
        chosen['confirmed'] = True
    elif layout == 'auto':
        chosen, err = detect_layout(rows)
        if chosen is None:
            # 固定列布局全部匹配失败时，按 t/ref 文件名角色兜底识别。
            # 只要每行都能可靠认出「恰好 1 个目标视频」，就按内容建任务，
            # 不再死磕列号（用户真实数据的目标视频常在非标准列位）。
            chosen = detect_content_layout(rows)
        if chosen is None:
            if err.startswith('T2V_NEED_CONFIRM：'):
                raise IntakeError(err[len('T2V_NEED_CONFIRM：'):])
            raise IntakeError(
                '无法确定列布局：%s\n请确认从原表整行复制（含样本ID列与素材链接列），'
                '或在「列布局」中手动选择；如果只复制了原表的一部分列（疑似局部复制），'
                '请从样本ID列开始整行复制。工具不猜测字段归属。' % err)
    else:
        chosen = LAYOUTS[layout]

    # 取所有真实列位（排除 ignored_from 这类非列位的辅助值），兼容
    # T2V 的 instruction/annotation 为 None 的情形。
    is_tv2 = is_t2v_layout(chosen)
    if is_tv2:
        matching = [header for row in rows if (header := _t2v_header(row))]
        if any(header['key'] != chosen['key'] for header in matching):
            raise IntakeError('所选布局与表头不符，请改为自动检测。')
        if matching:
            chosen = matching[0]
        min_cols = chosen.get('min_cols', 7)
        if chosen['key'] == 't2av':
            for row in rows:
                if _t2v_header(row) and len(row) >= 11:
                    if tuple(_section_name(value.lower()) for value in row[5:11]) != TV2_SECTIONS:
                        raise IntakeError('T2V 表头 F–K 与六栏顺序不符，请复制原表的完整列。')
    else:
        min_cols = max(chosen.get(key) or 0 for key in ('instruction','annotation','target')) + 1
    if is_tv2:
        notes = ['列布局：%s。六栏从 %s 列回填。'
                 % (chosen['id'], chosen.get('output_start', 'H'))]
    else:
        notes = ['列布局：%s。只保留 样本ID/任务类型/素材数量/原始指令/机标 与素材链接，'
                 '其余列（机判、机型、命中原文、人工与质检字段）不导出。' % chosen['id']]
    if markdown_mode:
        notes.append('Markdown 为兼容导入（容器级解码，非逐字节保真）；'
                     '如字段异常请改用原表单元格复制或导出TSV。')

    caption_idx = None
    if is_tv2:
        # caption_v2 是机标原文，直接落在 machine_annotation（layout 的 annotation 列位）。
        # 不再走回扫/已有caption 通道；核对稿由审核台六章编辑后另行产出。
        notes.append('T2V：机标原文用于六章预填。人工产出列不作为机标导入。')
        # 语义表（4 v1 独立字段）的机标在 semantic.v1_fields 里，不在 annotation
        # 列位；此时若照旧提示「未识别机标列」，会误导标注员去补录机标原文。
        if chosen['annotation'] is None and chosen.get('key') != 't2v_semantic':
            notes.append('未识别机标列。可以在审核台补录机标原文。')
    elif chosen.get('key') == 'r2v_review':
        caption_idx = 26
        notes.append('R2V 专项：Z 列为机标，AA 列为标注原稿，质检整页另存。')
    elif mode == 'rescan':
        try:
            caption_idx, cap_note = detect_caption_col(rows, chosen, caption_col)
            if cap_note:
                notes.append(cap_note)
            notes.append('回扫模式：已带入「已有caption」列（第%d列），'
                         '发送时标为「待复核的已有稿」，不替换机标。' % (caption_idx + 1))
        except IntakeError as exc:
            exc.notes = notes
            raise

    header_seen = False
    header_row = None
    tasks = []
    from . import t2v_semantic as _semantic
    semantic_key = chosen.get('key') == 't2v_semantic'
    for row_index, row in enumerate(rows):
        is_header = (_semantic.is_semantic_header(row) if semantic_key else
                     (_t2v_header(row) if is_tv2 else _looks_like_header(row)))
        if is_header:
            header_seen = True
            header_row = row
            notes.append('第%d个粘贴行识别为表头，已跳过。' % (row_index + 1))
            continue
        if len(row) < min_cols:
            first = row[0].strip() if row else ''
            if first.lower().startswith('http'):
                raise IntakeError(
                    '检测到疑似局部复制（首列是URL，常见于只复制了F:N段）。'
                    '请从原表样本ID列开始整行复制，或在「列布局」中手动选择。')
            raise IntakeError(
                '第%d个任务行只有%d列，不足「%s」所需的%d列。'
                '请从飞书原表完整复制该行，不要让工具猜测字段归属。'
                % (row_index + 1, len(row), chosen['id'], min_cols))
        sample_id = _row_identifier(row, chosen)
        if not sample_id:
            if is_tv2:
                raise IntakeError(
                    '第%d行缺少样本 ID：「原始数据ID」与「数据ID」都为空，请核对原表。'
                    % (row_index + 1))
            continue  # 空白行
        if sample_id.lower().startswith('http'):
            raise IntakeError(
                '第%d行首列是URL而非样本ID，疑似局部复制。请从原表样本ID列开始整行复制。'
                % (row_index + 1))
        if is_tv2 and not semantic_key and (not _SAMPLE_ID_RE.fullmatch(sample_id) or
                       any(_COUNT_RE.fullmatch(value.strip()) for value in row[3:5])):
            raise IntakeError('第%d行与所选 T2V 布局不符，请按原表分别导入。' % (row_index + 1))
        if is_tv2 and not semantic_key and ((chosen['key'] == 'tv2' and _looks_like_t2av(row))
                      or (chosen['key'] == 't2av' and _looks_like_tv2(row))):
            raise IntakeError('第%d行与所选布局不符，请改为自动检测。' % (row_index + 1))
        if is_tv2 and semantic_key:
            # 放宽最小列数不许放宽必需列本身：视频地址缺失仍要明确报错。
            target_col = chosen.get('target')
            if not isinstance(target_col, int) or target_col >= len(row):
                raise IntakeError(
                    '第%d行缺少视频地址列（疑似复制被截断），请从原表完整复制该行。'
                    % (row_index + 1))
            if not row[target_col].strip():
                raise IntakeError('第%d行视频地址为空，请核对原表。' % (row_index + 1))
        task = _build_task(row, row_index, source_name, chosen,
                           mode, caption_idx, header=header_row)
        # 三个序号各有用处：row_index/row_number 指粘贴里的物理行（含被跳过的表头），
        # data_index 指本批第几条任务行。混用会让「第几行」对不上号。
        task['provenance']['record']['data_index'] = len(tasks)
        tasks.append(task)

    if header_seen:
        notes.append('已按表头语义确认列布局。')
    if not tasks:
        # 表头已认出来却一条任务都没建成，通常不是「粘错内容」，而是行被截断/拆散。
        hint = ('表头已识别，但没有任何一行同时具备「样本ID」与「视频地址」。'
                '常见原因是复制时只取了部分列（视频地址列被截断），或该行被单元格内换行拆散。'
                if header_seen else
                '请确认复制的是原表任务行（首列为样本ID）。')
        raise IntakeError('未识别到任何任务行。' + hint)
    return tasks, notes


def named_media(row):
    """Use explicit file roles independently of spreadsheet column order."""
    result = {key: [] for key in ('target', 'image', 'video', 'audio')}
    roles = {'target_video':'target', 'reference_image':'image',
             'reference_video':'video', 'reference_audio':'audio'}
    for value in row:
        for url in _URL_RE.findall(value):
            name = urlsplit(url).path.rsplit('/', 1)[-1]
            match = re.search(r'_(target_video|reference_image|reference_video|reference_audio)_(\d+)\.[a-z0-9]+$', name, re.I)
            if match:
                key = roles[match.group(1).lower()]
                if url not in result[key]: result[key].append(url)
    for key in result:
        result[key].sort(key=lambda url: int(re.search(r'_(\d+)\.[a-z0-9]+$', urlsplit(url).path, re.I).group(1)))
    return result if len(result['target']) == 1 else None


def _row_identifier_ex(row, layout):
    """按「原始数据ID / 数据ID 二选一」取本行 ID，并返回它实际来自哪一列。

    语义表的两个 ID 列不要求同时存在：只要其中一个有值就算提供了 ID。
    因此这里按列位顺序取第一个非空值，而不是只读 layout['sample_id'] 那一列。
    非语义布局没有 id_columns，行为与过去完全一致。
    返回值第二项供来源坐标使用（§3.4）：未取到值时回退到首选列位。
    """
    indexes = layout.get('id_columns')
    if not indexes:
        only = layout.get('sample_id')
        indexes = [only] if isinstance(only, int) else []
    for index in indexes:
        if isinstance(index, int) and index < len(row):
            value = row[index].strip()
            if value and not value.lower().startswith('http'):
                return value, index
    return '', (indexes[0] if indexes else None)


def _row_identifier(row, layout):
    return _row_identifier_ex(row, layout)[0]


# 来源坐标里的「识别规则」文案：只描述真实判定依据，不用泛化措辞。
RULE_HEADER = '表头别名精确命中'
RULE_CONFIRMED = '用户逐列确认'
RULE_FIXED = '固定布局列位'
RULE_COLUMN = '按该列取全部链接，角色由列语义决定'


def _field_provenance(header, row, index, rule):
    """单字段来源坐标：列号（1 基给用户看）、表头原文、原始值与规则。"""
    valid = isinstance(index, int)
    raw = row[index] if valid and index < len(row) else ''
    head = header[index] if (header is not None and valid and index < len(header)) else ''
    # 飞书导出的首列表头常带 BOM，展示时去掉，避免「﻿raw_id」这种脏值进入界面。
    head = head.replace('\ufeff', '').strip()
    return {'column': (index + 1) if valid else None,
            'column_index': index if valid else None,
            'header': head or '',
            'raw': raw,
            'rule': rule}


def _kept_source_columns(layout, header):
    """就地修正只保留「可能被映射」的列，其余管理列一律不进状态文件。

    允许映射的列 = 当前布局已映射的核心列 + 表头能命中字段别名的列。
    这样既够改列，又不会把标注员姓名、质检人、质检意见等他人字段写进任务 JSON
    （既有隐私契约 test_columns_after_six_outputs_are_never_read 会盯着这条）。
    """
    from . import t2v_semantic
    kept = set()
    for value in (layout or {}).values():
        if isinstance(value, int):
            kept.add(value)
    for value in ((layout or {}).get('semantic') or {}).values():
        if isinstance(value, int):
            kept.add(value)
    for value in ((layout or {}).get('id_columns') or []):
        if isinstance(value, int):
            kept.add(value)
    if header:
        for index, cell in enumerate(header):
            if t2v_semantic.match_field(cell):
                kept.add(index)
    return sorted(kept)


def _source_cells(row, layout, header):
    cells = {}
    for index in _kept_source_columns(layout, header):
        if index < len(row):
            cells[str(index)] = row[index]
    return cells


def _build_task(row, row_index, source_name, layout, mode='normal', caption_col=None,
                header=None):
    sample_id, sample_col = _row_identifier_ex(row, layout)
    issues = []
    is_tv2 = is_t2v_layout(layout)
    media = named_media(row)

    def cell(key):
        if media is not None and key in media:
            return '\n'.join(media[key])
        idx = layout.get(key)
        return row[idx] if idx is not None and idx < len(row) else ''

    declared_counts = _parse_declared_counts(cell('count'))
    if cell('count').strip() and declared_counts is None:
        issues.append({'code': 'E_UNPARSEABLE', 'severity': 'warn',
                       'message': '第%d行 素材数量列无法解析为 图/视频/音频：%r'
                                  % (row_index + 1, cell('count'))})

    assets, url_notes = [], []
    backup_url = None
    for key, role in (('image', ROLE_IMAGE), ('audio', ROLE_AUDIO),
                      ('video', ROLE_VIDEO), ('target', ROLE_TARGET)):
        raw_links = cell(key)
        if is_tv2 and key == 'target':
            urls, dropped = _t2v_video_urls(raw_links)
            backups, _ = _t2v_video_urls(cell('backup'))
            if not urls and len(backups) == 1:
                urls = backups
            elif len(urls) == 1 and len(backups) == 1 and backups[0] != urls[0]:
                backup_url = backups[0]
            if len(backups) > 1:
                issues.append({'code': 'TV2_BACKUP_AMBIGUOUS', 'severity': 'warn',
                               'message': '备用视频列含多个链接，本题只使用主地址。'})
            if len(urls) > 1:
                issues.append({'code': 'TV2_TARGET_AMBIGUOUS', 'severity': 'block',
                               'message': '同一视频列含多个地址，请保留一条主视频链接。'})
                urls = []
        else:
            urls, dropped = _extract_urls(raw_links)
        for dup in dropped:
            url_notes.append('完全重复链接已忽略：%s' % dup)
        pending_no_number = []
        for url in urls:
            filename = _basename(url)
            number = _number_from_filename(filename) or None
            expected_prefix = '%s_%s_' % (sample_id, ROLE_NAME_IN_FILE[role])
            # T2V 原片与纯哈希文件名（如 64 位 SHA256 或 image_1_<hash>）本就不带
            # 「样本ID_角色_」前缀，跳过该告警以免制造无意义的待核噪音。
            stem = filename.rsplit('.', 1)[0]
            hash_named = bool(re.fullmatch(r'[0-9a-fA-F]{16,}', stem)
                              or re.fullmatch(r'(?:image|audio|video)_\d+_[0-9a-fA-F]{8,}', stem, re.I))
            mismatch = (not is_tv2) and (not hash_named) and not filename.startswith(expected_prefix)
            assets.append({
                'role': role, 'url': url, 'original_filename': filename,
                'index': number,
                'number_source': 'filename' if number is not None else 'order',
                'filename_mismatch': mismatch,
                'issue': ('文件名前缀与本题样本/角色不符（期望 %s 开头），已标记待核，未改号'
                          % expected_prefix) if mismatch else None,
                'source_order': len(assets),
                # 来源坐标（§3.4）：这条链接取自哪一列、表头原文、用什么规则判角色。
                'source_column': (layout.get(key) + 1) if isinstance(layout.get(key), int) else None,
                'source_header': (header[layout[key]] if header is not None
                                  and isinstance(layout.get(key), int)
                                  and layout[key] < len(header) else ''),
                'source_rule': RULE_COLUMN,
            })
            if is_tv2 and backup_url:
                assets[-1]['fallback_url'] = backup_url
            if number is None:
                pending_no_number.append(assets[-1])
        used = {a['index'] for a in assets if a['role'] == role and a['index'] is not None}
        nxt = 1
        for a in pending_no_number:
            while nxt in used:
                nxt += 1
            a['index'] = nxt
            a['number_source'] = 'order'
            a['issue'] = (a['issue'] + '；' if a['issue'] else '') + \
                '文件名无可靠编号，已按来源顺序编为_%02d' % nxt
            used.add(nxt)
            nxt += 1

    for role in (ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO):
        nums = sorted(a['index'] for a in assets if a['role'] == role)
        if nums:
            gaps = [n for n in range(1, nums[-1] + 1) if n not in nums]
            if gaps:
                issues.append({'code': 'NUMBER_GAP', 'severity': 'warn',
                               'message': '第%d行 %s 编号存在缺口 %s，已按原编号保留，未重排。'
                                          % (row_index + 1, role,
                                             ','.join(str(g) for g in gaps))})
            same = {}
            for a in assets:
                if a['role'] != role:
                    continue
                same.setdefault(a['index'], set()).add(a['url'])
            dup = {n: urls for n, urls in same.items() if len(urls) > 1}
            if dup:
                issues.append({'code': 'NUMBER_CONFLICT', 'severity': 'warn',
                               'message': '第%d行 %s 同一编号对应多个不同链接：%s，已标记待核。'
                                          % (row_index + 1, role,
                                             '; '.join('编号%d' % n for n in sorted(dup)))})

    actual = {role: sum(1 for a in assets if a['role'] == role)
              for role in (ROLE_IMAGE, ROLE_VIDEO, ROLE_AUDIO, ROLE_TARGET)}
    if declared_counts and (actual[ROLE_IMAGE] != declared_counts['image']
                            or actual[ROLE_VIDEO] != declared_counts['video']
                            or actual[ROLE_AUDIO] != declared_counts['audio']):
        missing = []
        for role, ref in ((ROLE_IMAGE, '图片'), (ROLE_VIDEO, '视频'), (ROLE_AUDIO, '音频')):
            available = {a['index'] for a in assets if a['role'] == role}
            refs = set(re.findall(r'<%s(\d+)>' % ref, cell('instruction') + '\n' + cell('annotation')))
            missing.extend('%s%s' % (ref, n) for n in sorted(map(int, refs)) if n not in available)
        issues.append({'code': 'COUNT_MISMATCH', 'severity': 'warn',
                       'message': '第%d行 素材数量声明 图%s/视频%s/音频%s，实际解析 图%d/视频%d/音频%d，'
                                  '%s请核对原表素材列。'
                                  % (row_index + 1, declared_counts['image'],
                                     declared_counts['video'], declared_counts['audio'],
                                     actual[ROLE_IMAGE], actual[ROLE_VIDEO], actual[ROLE_AUDIO],
                                     ('文稿引用未解析：%s。' % '、'.join(missing)) if missing else '')})
    n_target = actual[ROLE_TARGET]
    if n_target != 1:
        issues.append({'code': 'TARGET_COUNT', 'severity': 'block',
                       'message': '第%d行 目标视频列解析到%d个链接（正常应为1个），'
                                  '本题暂不标记“材料齐全”。' % (row_index + 1, n_target)})

    existing_caption = ''
    if ((mode == 'rescan' or layout.get('key') == 'r2v_review'
         or str(layout.get('key', '')).endswith('-template'))
            and caption_col is not None and caption_col < len(row)):
        existing_caption = row[caption_col].strip()

    tv2_meta = None
    tv2_sections = None
    semantic_v1 = semantic_v2 = semantic_quality = None
    semantic_mode = None
    if is_tv2 and layout.get('key') == 't2v_semantic':
        # 真实作业表：既支持 4 个 v1 独立字段，也支持整篇 Caption V2 一稿 + 6 列 v2 二稿。
        from . import t2v_semantic as _semantic
        columns = layout.get('semantic', {})

        def semantic_cell(field):
            index = columns.get(field)
            return row[index] if index is not None and index < len(row) else ''

        has_v1 = any(f in columns for f in _semantic.V1_FIELDS)
        semantic_v1 = ({_semantic.SECTION_NAMES[f]: semantic_cell(f)
                        for f in _semantic.V1_FIELDS} if has_v1 else None)
        semantic_v2 = {_semantic.SECTION_NAMES[f]: semantic_cell(f)
                       for f in _semantic.V2_FIELDS}
        semantic_quality = semantic_cell('quality_opinion')
        cap_v2_text = semantic_cell('caption_v2')
        if cap_v2_text.strip():
            tv2_sections = split_tv2_sections(cap_v2_text)['sections']
        # 工作模式按「本行实际是否有人标内容」判定，而不是表头列是否存在：
        # 表头齐全但 v2 全空仍是单机标，应进标注工作稿。
        semantic_mode = 'quality' if any(v.strip() for v in semantic_v2.values()) else 'annotate'
        tv2_meta = {
            'title': '', 'content_type': '', 'broadcast': '', 'style': '',
            'raw_id': semantic_cell('raw_id') or sample_id,
            'audio_track': '', 'output_start': '—',
            'machine_column': ('Caption V2' if cap_v2_text.strip()
                               else '、'.join(_semantic.SECTION_NAMES[f] for f in _semantic.V1_FIELDS)),
            'semantic': True, 'work_mode': semantic_mode,
            'v1_fields': semantic_v1, 'v2_fields': semantic_v2,
            'quality_opinion': semantic_quality,
        }
        if has_v1:
            issues.append({'code': 'T2V_SEMANTIC', 'severity': 'info',
                           'message': 'T2V 语义表：4 个 v1 独立只读、6 个 v2 独立编辑保存；'
                                      '未把 v1 拼接成六章。质检意见独立字段。'})
    elif is_tv2:
        tv2_meta = {
            'title': cell('title'),
            'content_type': cell('content_type'),
            'broadcast': cell('broadcast'),
            'style': cell('style'),
            'raw_id': cell('raw_id'),
            'audio_track': cell('audio_track'),
            'output_start': layout.get('output_start', 'H'),
            'machine_column': layout['annotation'],
        }
        machine_text = cell('annotation')
        split = split_tv2_sections(machine_text)
        tv2_sections = split['sections']
        if split['duplicates']:
            issues.append({'code': 'TV2_SECTION_DUPLICATE', 'severity': 'warn',
                           'message': '机标有重复章节：%s，已按原顺序合并，请核对。'
                                      % '、'.join(split['duplicates'])})
        if split['missing']:
            issues.append({'code': 'TV2_SECTION_MISSING', 'severity': 'warn',
                           'message': '第%d行 caption_v2 缺少章节：%s（核对稿该栏预填为空，'
                                      '机标原文未补写、未改动）。'
                                      % (row_index + 1, '、'.join(split['missing']))})
        if split['prefix'].strip():
            issues.append({'code': 'TV2_SECTION_PREFIX', 'severity': 'warn',
                           'message': '第%d行 caption_v2 首个 ## 前有 %d 字前置文本，'
                                      '不属于六章，已保留在机标原文，未并入任何核对栏。'
                                      % (row_index + 1, len(split['prefix'].strip()))})
        if split['extras']:
            issues.append({'code': 'TV2_SECTION_EXTRA', 'severity': 'warn',
                           'message': '第%d行 caption_v2 含六章之外的章节：%s，'
                                      '已保留在机标原文，未并入核对栏。'
                                      % (row_index + 1,
                                         '、'.join(t for t, _ in split['extras']))})

    # 语义表：机标只读原文 = 4 个 v1 逐列展示（用换行并列，不拆章节、不猜映射）。
    machine_text = cell('annotation')
    if semantic_v1 is not None:
        from . import t2v_semantic as _semantic
        machine_text = '\n'.join('%s：%s' % (name, semantic_v1[name])
                                 for name in map(_semantic.SECTION_NAMES.get,
                                                 _semantic.V1_FIELDS))

    # §3.4 来源坐标：每个核心结果都能追溯到行、列号、表头原文、原始值与识别规则。
    # 列号给 1 基（与用户看到的表格一致），column_index 留 0 基供回填使用。
    prov_rule = RULE_CONFIRMED if layout.get('confirmed') else RULE_HEADER
    prov_fields = {}
    semantic_columns = layout.get('semantic') or {}
    if semantic_columns:
        for field, index in semantic_columns.items():
            prov_fields[field] = _field_provenance(header, row, index, prov_rule)
        # 二选一 ID：以真实取到值的那一列为准，未取到时回退首选列。
        prov_fields['sample_id'] = _field_provenance(header, row, sample_col, prov_rule)
    else:
        base_rule = RULE_HEADER if header is not None else RULE_FIXED
        for key in ('sample_id', 'task_type', 'count', 'image', 'audio', 'video',
                    'target', 'instruction', 'annotation', 'raw_id', 'backup'):
            index = layout.get(key)
            if isinstance(index, int):
                prov_fields[key] = _field_provenance(header, row, index, base_rule)
        if prov_fields:
            prov_fields['sample_id'] = _field_provenance(header, row, sample_col, base_rule)
    provenance = {
        'record': {'row_index': row_index, 'row_number': row_index + 1,
                   'sample_id': sample_id, 'source_name': source_name,
                   'layout': layout.get('id'), 'header_present': header is not None,
                   # 原行真实宽度：飞书导出会裁掉尾部空列，要能和「管理列没保留」区分开。
                   'source_width': len(row)},
        'fields': prov_fields,
    }

    return {
        'task_uid': identity.make_task_uid(),
        'sample_id': sample_id,
        'project': 't2v' if is_tv2 else 'r2v',
        'tv2_meta': tv2_meta,
        'tv2_sections': tv2_sections,
        # T2V 语义模式：4 个 v1 / 6 个 v2 / 质检意见各自独立，只读来源与工作稿分离。
        't2v_v1_fields': semantic_v1,
        't2v_v2_fields': semantic_v2,
        't2v_quality_opinion': semantic_quality,
        't2v_work_mode': semantic_mode,
        'mark_c_sections': _mark_c_sections(row, layout) if is_tv2 else None,
        'original_row': identity.row_from_header(header, row),
        'display_id': None,    # 自由显示编号（如 24-返修 / A组 / 周一回扫）
        'note': None,          # 自由备注
        'mode': 'normal' if is_tv2 else mode,
        'existing_caption': existing_caption,  # 回扫带入的已有稿（待复核）
        'task_type_raw': cell('task_type'),
        'source_pool_raw': cell('source_pool'),
        'declared_duration_raw': cell('duration'),
        'declared_counts_raw': cell('count'),
        'declared_counts': declared_counts,
        'original_instruction': cell('instruction'),   # 原文，允许空
        'machine_annotation': machine_text,            # 原文，待核实
        'assets': assets,
        'issues': issues,
        'url_notes': url_notes,
        'source_index': row_index,
        'source_name': source_name,
        'layout': layout['id'],
        # raw_paste 只保留「允许字段」对应列（A:N 及回扫 caption 列），
        # 不含被忽略的人工/质检/管理列，避免把他人成稿或合成标记写进状态文件。
        'raw_paste': _allowed_raw(row, layout, mode, caption_col),
        # §3.4 来源坐标：行号、列号、表头原文、原始值、识别规则。
        'provenance': provenance,
        # §4.3 就地修正前提：保留「可能被映射的列」原值，换列时不必重新粘贴。
        # 只存允许映射的列（见表头别名与当前布局），管理列不进状态文件。
        'source_cells': _source_cells(row, layout, header),
        'edit_history': [],
    }


def _mark_c_sections(row, layout):
    """质检粘贴里六列标注成果 → 独立的只读「标C」来源；不进 raw_paste。"""
    from . import markc
    try:
        return markc.extract(row, layout)
    except ValueError as exc:
        raise IntakeError(str(exc)) from None


def _allowed_raw(row, layout, mode, caption_col):
    """构造只含允许字段的原始粘贴片段，用于「更新当前任务」的可追溯，不含被忽略列。"""
    cols = [layout['sample_id'], layout['task_type'], layout['count'],
            layout['image'], layout['audio'], layout['video'], layout['target'],
            layout['instruction'], layout['annotation']]
    if is_t2v_layout(layout):
        cols.extend(layout.get(key) for key in
                    ('backup', 'raw_id', 'audio_track', 'title', 'content_type', 'broadcast', 'style'))
    cols = sorted({c for c in cols if c is not None and c < len(row)})
    parts = [row[c] for c in cols]
    if (mode == 'rescan' or layout.get('key') == 'r2v_review') and caption_col is not None and caption_col < len(row):
        parts.append(row[caption_col])
    return '\t'.join(parts)


def split_paste_rows(text):
    """把粘贴内容切成逻辑行，供模板预览与显式映射导入使用。"""
    if not text or not text.strip():
        raise IntakeError('输入为空，请从原表复制任务行后粘贴。')
    if _is_markdown_table(text):
        rows = _parse_markdown_table(text)
    else:
        rows = _split_rows_tsv(text)
    return [r for r in rows if any(c.strip() for c in r)]


def _merge_reference_columns(row, layout):
    """把一对多参考列合并进首个映射列，其余置空；不改动其他字段列。"""
    merged = list(row)
    for role in ('image', 'audio', 'video'):
        cols = (layout.get('extra_reference_cols') or {}).get(role) or []
        if len(cols) <= 1:
            continue
        parts = []
        for index in cols:
            if index < len(merged) and merged[index].strip():
                parts.append(merged[index])
        head = cols[0]
        if head < len(merged):
            merged[head] = '\n'.join(parts)
        for index in cols[1:]:
            if index < len(merged):
                merged[index] = ''
    return merged


def parse_with_template(text, layout, source_name='项目模板'):
    """按已确认的字段映射导入，不做任何猜测。

    必需字段缺失、列数不足、行结构异常时抛 IntakeError，整批不进入正式任务。
    单题内容问题仍记入该题 issues，不拖垮其他题。
    """
    rows = split_paste_rows(text)
    project = 't2v' if is_t2v_layout(layout) else 'r2v'
    needed = max([layout.get('sample_id') or 0, layout.get('target') or 0] + [
        c for role in ('image', 'audio', 'video')
        for c in ((layout.get('extra_reference_cols') or {}).get(role) or [])])
    tasks = []
    for index, row in enumerate(rows):
        if len(row) <= needed:
            raise IntakeError(
                '第%d行只有%d列，少于模板要求的第%d列；请确认从样本ID列开始整行复制。'
                % (index + 1, len(row), needed + 1))
        sample = row[layout['sample_id']].strip() if layout['sample_id'] < len(row) else ''
        if not sample:
            raise IntakeError('第%d行样本ID为空，无法按模板导入。' % (index + 1))
        if sample.lower().startswith('http'):
            raise IntakeError('第%d行首列是链接而非样本ID，疑似局部复制；请整行复制。' % (index + 1))
        merged = _merge_reference_columns(row, layout)
        tasks.append(_build_task(merged, index, source_name, layout,
                                 'normal', layout.get('caption')))
    if not tasks:
        raise IntakeError('未识别到任何任务行。')
    notes = ['按项目模板导入：%s。字段对应已确认，本次未重新猜测。' % layout.get('id', '模板')]
    return tasks, notes


def merge_into(existing, parsed, mode='normal'):
    """把解析结果追加合并到现有任务列表（不替换、不清空）。

    返回 (merged, actions)：
    - 进行中的完全重复任务 → 复用并提示已存在；
    - 已归档或回收站里的完全重复任务 → 恢复原题，保留身份与稿件；
    - 同样本但内容变化 → 追加为新题，并标记 version_diff（UI 可提示「更新」）；
    - 全新 → 追加。
    已解析任务的 task_uid 保持不变；新任务生成新 uid。
    """
    for task in parsed:
        documents = (task.get(key) for key in (
            'original_instruction', 'machine_annotation', 'existing_caption',
            't2v_v2_fields', 't2v_quality_opinion', 'mark_c_sections'))
        if not task.get('assets') and not any(
                value.strip() if isinstance(value, str) else
                any(str(part or '').strip() for part in value.values()) if isinstance(value, dict) else False
                for value in documents):
            raise IntakeError('样本 %s 未识别到素材或文稿，本次未入队。请核对原表并重试。'
                              % task.get('sample_id', '未知'))
    actions = []
    merged = list(existing)
    seen_uids = {t.get('task_uid') for t in merged}
    next_order = max((t.get('list_order', i) for i,t in enumerate(merged)), default=-1)+1
    for task in parsed:
        # Prefer an already visible copy if old batches contain several copies.
        candidates = [t for t in merged if t.get('task_status','active')=='active']
        candidates += [t for t in merged if t.get('task_status','active')!='active']
        if task.get('existing_caption'):
            for prior in candidates:
                if not prior.get('existing_caption') and identity.content_signature(prior)==identity.content_signature({**task,'existing_caption':''}):
                    prior['existing_caption']=task['existing_caption'];break
        dup = identity.find_duplicate(candidates, task)
        if dup is not None:
            previous_status = dup.get('task_status','active')
            if previous_status in ('archived','trashed'):
                dup['task_status'] = 'active'
                dup['list_order'] = next_order
                next_order += 1
                merged = [t for t in merged if t is not dup]+[dup]
                actions.append({'action':'restored','sample_id':dup['sample_id'],
                                'task_key':identity.task_key(dup),'previous_status':previous_status,
                                'message':'%s 已从%s恢复到列表，原题号、素材和稿件保留。'
                                          % (dup['sample_id'],'归档' if previous_status=='archived' else '回收站')})
                continue
            where = ('第%s行 ' % task['original_row']) if task.get('original_row') is not None else ''
            actions.append({'action': 'duplicate', 'sample_id': task['sample_id'],
                            'task_key':identity.task_key(dup),
                            'message': '%s%s 与已有任务内容完全相同，已复用，未重复添加。'
                                       % (where, task['sample_id'])})
            continue
        same_sample = [t for t in merged if t.get('sample_id') == task['sample_id']]
        if same_sample:
            diffs = identity.content_diff(same_sample[0], task)
            task['version_diff'] = diffs
            where = ('第%s行 ' % task['original_row']) if task.get('original_row') is not None else ''
            actions.append({'action': 'version_diff', 'sample_id': task['sample_id'],
                            'message': '%s%s 与已有同样本任务内容不同（%s）；已作为新任务追加，'
                                       '你可在选中旧题后点「更新当前任务」覆盖（旧内容保留在原始粘贴中）。'
                                       % (where, task['sample_id'],
                                          '、'.join(diffs) or '内容有变化')})
        if task.get('task_uid') in seen_uids:
            task['task_uid'] = identity.make_task_uid()
        seen_uids.add(task['task_uid'])
        task['task_status'] = 'active'
        task['list_order'] = next_order
        next_order += 1
        merged.append(task)
        actions.append({'action':'added','sample_id':task['sample_id'],
                        'task_key':identity.task_key(task),'message':'%s 已追加到任务列表。'%task['sample_id']})
    return merged, actions
