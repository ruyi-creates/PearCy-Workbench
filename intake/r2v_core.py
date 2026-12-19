"""R2V 三块核心数据解析器（R2V 主流程默认路径）。

设计约束（来自 R2V-PearCy 改造实施与验收规格 + 返修质检意见）：
1. 只抓三块：参考素材 / 目标视频 / 机标文稿+标注文稿。可选列默认忽略。
2. 不用固定列号；素材按文件名/路径 token + 扩展名，文稿按候选信号评分。
3. TSV 逐单元格保真：制表符分列、引号内换行保留、空列保留。
4. 每条逻辑记录独立成任务（parse_row / parse_tasks），表头不生成任务。
5. 每个核心结果带来源坐标，支持点选来源列/文稿自动生成规则。
6. parse_core 保留聚合视图，兼容旧调用方；主流程一律使用 parse_tasks。
"""
import csv
import hashlib
import io
import re

from .model import (IntakeError, ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO,
                    ROLE_TARGET, ROLE_LABELS)

DEFAULT_ROLE_TOKENS = {
    ROLE_IMAGE: ('reference_image', 'ref_img', 'referenceimg'),
    ROLE_AUDIO: ('reference_audio', 'ref_audio', 'referenceaudio', 'ref_sound'),
    ROLE_VIDEO: ('reference_video', 'ref_video', 'referencevid'),
    ROLE_TARGET: ('target_video', 'targetvideo', 'target_clip'),
}
EXTENSIONS = {
    ROLE_IMAGE: ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'),
    ROLE_AUDIO: ('.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg'),
    ROLE_VIDEO: ('.mp4', '.mov', '.mkv', '.webm', '.avi'),
    ROLE_TARGET: ('.mp4', '.mov', '.mkv', '.webm', '.avi'),
}
URL_RE = re.compile(r'https?://[^\s<>"\'\u200b]+', re.I)
_QUERY_SPLIT = re.compile(r'[?#]')

SECTION_TITLES = (
    '任务类型', 'task_type', 'subtask_type', '参考关系标签', 'similarity_label',
    'similarity_tag', '视觉标签', '听觉标签', 'audio_similarity_tag', '输入描述',
    'brief_captions', '基调', '场景', '主体', '画面元素', '总结', '自然指令',
    '提示', '目标视频', '输出', '约束', '负面', '风格',
)
_HEADING_RE = re.compile(r'^\s*##\s*([^\r\n:：]{1,24})', re.M)


def _logical_rows(text):
    """逐单元格保真解析 TSV；引号内换行保留、空列保留、原值不改写。"""
    if text is None or not str(text).strip():
        raise IntakeError('输入为空，请从原表复制任务行后粘贴。')
    text = str(text)
    if text.startswith('\ufeff'):
        text = text[1:]
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    try:
        rows = list(csv.reader(io.StringIO(text, newline=''), delimiter='\t',
                               quotechar='"', doublequote=True))
    except csv.Error as exc:
        raise IntakeError('表格解析失败：%s。原始输入已保留，请核对引号是否成对。' % exc)
    return [r for r in rows if any(str(c).strip() for c in r)]


def _row_tsv(row):
    """把一条逻辑行还原为合法 TSV（含引号转义），供回填单独使用。"""
    buffer = io.StringIO(newline='')
    csv.writer(buffer, delimiter='\t', lineterminator='\n').writerow(row)
    return buffer.getvalue()


def _filename(url):
    return _QUERY_SPLIT.split(url, 1)[0].rsplit('/', 1)[-1]


def _extension_ok(url, role):
    name = _filename(url).lower()
    return any(name.endswith(ext) for ext in EXTENSIONS.get(role, ()))


def _role_of(url, tokens=None):
    """返回 (role, matched_token, source)，不依赖固定列号。"""
    tokens = DEFAULT_ROLE_TOKENS if tokens is None else tokens
    path = _QUERY_SPLIT.split(url, 1)[0].lower()
    name = path.rsplit('/', 1)[-1]
    if not name:
        return None, None, None
    for role, names in tokens.items():
        for token in names:
            if token in name:
                return role, token, 'filename'
    if '/targets/' in path or '/target/' in path:
        return ROLE_TARGET, 'path:targets', 'path'
    if '/references/' in path or '/reference/' in path:
        for prefix, role in (('image', ROLE_IMAGE), ('audio', ROLE_AUDIO),
                             ('video', ROLE_VIDEO)):
            if re.search(r'(^|_)(' + prefix + r')_\d', name):
                return role, 'path:references+' + prefix, 'path'
        # 路径只确定“参考素材”，后缀决定类型；未知后缀不猜。
        for role in (ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO):
            if _extension_ok(url, role):
                return role, 'path:references+extension', 'path+extension'
        return None, None, None
    for prefix, role in (('image', ROLE_IMAGE), ('audio', ROLE_AUDIO),
                         ('video', ROLE_VIDEO)):
        if re.search(r'(^|_)(' + prefix + r')_\d', name):
            return role, 'filename:' + prefix, 'filename'
    return None, None, None


def _urls_in_cell(value):
    """单元格内多条 URL：保序保留，不静默去重。"""
    return [m.group(0) for m in URL_RE.finditer(str(value or ''))]


def _structured_score(value):
    text = str(value or '')
    titles = [m.group(1).strip() for m in _HEADING_RE.finditer(text)]
    hits = sum(1 for t in titles if t in SECTION_TITLES)
    return hits, len(titles), len(text)


def _manuscript_score(value):
    """文稿候选信号评分：章节名只是置信度，不再是唯一入场条件。

    返回 (score, details)：score>=3 视为可靠候选。信号包括未知章节名、
    长文本、多段落、非 URL 内容与成对相邻列（后者在行级加分）。
    """
    text = str(value or '')
    hits, headings, length = _structured_score(text)
    url_chars = sum(len(m.group(0)) for m in URL_RE.finditer(text))
    density = url_chars / max(1, length)
    paragraphs = [line for line in text.splitlines()
                  if line.strip() and not URL_RE.search(line)]
    score, reasons = 0, []
    if hits >= 2:
        score += 3; reasons.append('已知章节x%d' % hits)
    elif hits == 1:
        score += 2; reasons.append('已知章节x1')
    elif headings >= 2:
        score += 2; reasons.append('章节标题x%d(名称可变)' % headings)
    elif headings == 1:
        score += 1; reasons.append('章节标题x1(名称可变)')
    if length >= 120:
        score += 2; reasons.append('长文本%d字' % length)
    elif length >= 45:
        score += 1; reasons.append('长文本%d字' % length)
    if len(paragraphs) >= 3:
        score += 1; reasons.append('多段落%d段' % len(paragraphs))
    if length >= 40 and density < 0.05:
        score += 1; reasons.append('非URL正文')
    if not headings and length >= 50 and density < 0.05:
        score += 1; reasons.append('通用长段落正文')
    # 链接为主、正文极短的单元格，以及单章节「## 提示」派生内容不参与文稿候选。
    titles = [m.group(1).strip() for m in _HEADING_RE.finditer(text)]
    derived = (headings == 1 and titles and titles[0] in ('提示', '输出', '总结')
               and length < 200)
    structured = hits >= 2 or headings >= 2
    if density >= 0.2 or length < (24 if structured else 40) or derived:
        return 0, {'hits': hits, 'headings': headings, 'length': length,
                   'reasons': ['正文不足、链接为主或派生内容']}
    return score, {'hits': hits, 'headings': headings, 'length': length,
                   'paragraphs': len(paragraphs), 'reasons': reasons}


def _is_manuscript(value):
    """兼容旧调用：是否达到可靠文稿候选阈值。"""
    score, _ = _manuscript_score(value)
    return score >= 3


def _header_path(headers, col):
    head = headers[0][1] if headers else []
    if col < len(head) and str(head[col]).strip():
        return str(head[col]).strip()
    return ''


def _validate_tokens(tokens):
    if tokens is None:
        return None
    if not isinstance(tokens, dict):
        raise IntakeError('素材识别规则必须是按角色分组的对象。')
    allowed = {ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO, ROLE_TARGET}
    unknown = set(tokens) - allowed
    if unknown:
        raise IntakeError('素材识别规则含未知角色：%s' % ','.join(sorted(map(str, unknown))))
    clean = {}
    for role, values in tokens.items():
        if not isinstance(values, (list, tuple)) or any(
                not isinstance(v, str) or not v.strip() for v in values):
            raise IntakeError('%s 的识别标识必须是非空字符串数组。' % ROLE_LABELS.get(role, role))
        clean[role] = tuple(v.strip().lower() for v in values)
    return clean


def _validate_rules(rules):
    """点选生成的规则：{references:{列号:角色}, targets:[列号], manuscripts:{machine:列,annotated:列}}。"""
    if not rules:
        return {}
    if not isinstance(rules, dict):
        raise IntakeError('来源规则格式无效。')
    clean = {}
    roles = rules.get('references') or {}
    if not isinstance(roles, dict):
        raise IntakeError('素材来源规则格式无效。')
    for key, role in roles.items():
        try:
            col = int(key)
        except (TypeError, ValueError):
            raise IntakeError('素材来源列号无效。')
        if role not in (ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO, ROLE_TARGET):
            raise IntakeError('素材角色无效：%s' % role)
        clean.setdefault('references', {})[col] = role
    targets = rules.get('targets') or []
    if not isinstance(targets, (list, tuple)):
        raise IntakeError('目标视频来源规则格式无效。')
    clean['targets'] = []
    for key in targets:
        try:
            clean['targets'].append(int(key))
        except (TypeError, ValueError):
            raise IntakeError('目标视频列号无效。')
    manuscripts = rules.get('manuscripts') or {}
    if not isinstance(manuscripts, dict):
        raise IntakeError('文稿来源规则格式无效。')
    clean['manuscripts'] = {}
    for key in ('machine', 'annotated'):
        if key in manuscripts and manuscripts[key] is not None and manuscripts[key] != '':
            try:
                clean['manuscripts'][key] = int(manuscripts[key])
            except (TypeError, ValueError):
                raise IntakeError('%s 文稿列号无效。' % key)
    return clean


_AUDIT_HEADER_WORDS = (
    '质检备注', '质检意见', '驳回理由', '严重问题', '轻微问题', '格式问题',
    '回扫总结问题备注', '二审', '三审', '审核意见', '复核意见', '质检管理', '验收',
)


def _is_audit_header(header_name):
    h = re.sub(r'\s+', '', str(header_name or '')).lower()
    return bool(h and any(w in h for w in _AUDIT_HEADER_WORDS))


def _role_from_header(header_name, url):
    """当 URL 文件名是纯哈希且不含路径关键字时，按表头列名辅助识别素材角色。"""
    h = re.sub(r'\s+', '', str(header_name or '')).lower()
    if not h:
        return None, None, None
    if '目标视频' in h or 'target' in h or '主视频' in h or h in ('boss', 'boss链接'):
        return ROLE_TARGET, 'header:target', 'header'
    if '参考图' in h or '图片' in h:
        return ROLE_IMAGE, 'header:image', 'header'
    if '参考音' in h or '音频' in h:
        return ROLE_AUDIO, 'header:audio', 'header'
    if '参考视' in h or '视频' in h:
        return ROLE_VIDEO, 'header:video', 'header'
    if '参考素材' in h or '参考' in h:
        for role in (ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO):
            if _extension_ok(url, role):
                return role, 'header:ref+extension', 'header+extension'
    return None, None, None


def _pick_id(row, headers):
    """从表头名/短标识推断任务 ID；不依赖固定列号，支持 35~80 字符长 ID 与 64 位哈希。"""
    head = headers[0][1] if headers else []
    for col, cell in enumerate(row):
        text = str(cell).strip()
        if not text or URL_RE.search(text) or '\n' in text:
            continue
        name = str(head[col]).strip().lower() if col < len(head) else ''
        looks_id = bool(re.search(r'(id|编号|样本|任务号|切片|video)', name))
        # 36 字符 UUID、长样本 ID（如 XH_gcbfJ0yeb3c_cut_000008_tn_000007）与 64 位哈希均属真实样本 ID。
        uuid_id = bool(re.fullmatch(
            r'\{?[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}\}?', text))
        short_id = bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{2,79}', text))
        if uuid_id or (looks_id and short_id) or (short_id and len(text) >= 6):
            return text, col
    return '', None


def parse_row(row, row_index, headers=None, tokens=None, rules=None,
              declared_counts=None, source_name='粘贴输入'):
    """解析单条逻辑记录，返回带三块与来源坐标的任务草稿。

    rules 来自用户点选（不要求手填列号），显式覆盖自动识别结果。
    """
    headers = headers or []
    tokens = _validate_tokens(tokens)
    rules = _validate_rules(rules)
    references = {ROLE_IMAGE: [], ROLE_AUDIO: [], ROLE_VIDEO: []}
    targets = []
    anomalies = []
    coord_of = lambda col: {'row': row_index, 'col': col,
                            'header': _header_path(headers, col),
                            'cell': str(row[col]) if col < len(row) else ''}

    explicit_roles = rules.get('references', {})
    explicit_targets = set(rules.get('targets', []))
    unclassified_videos = []
    for col, value in enumerate(row):
        urls = _urls_in_cell(value)
        if not urls:
            continue
        col_header = _header_path(headers, col)
        for url in urls:
            coord = coord_of(col)
            coord['rule'] = 'role-token:filename'
            if col in explicit_targets:
                role, token, source = ROLE_TARGET, 'user-pick:column', 'user-pick'
            elif col in explicit_roles:
                role, token, source = explicit_roles[col], 'user-pick:column', 'user-pick'
            else:
                role, token, source = _role_of(url, tokens)
                if role is None:
                    role, token, source = _role_from_header(col_header, url)
                if role is None:
                    # 无表头纯哈希链接：图片与音频扩展名只能属于参考图/参考音，不会与目标视频混淆。
                    if _extension_ok(url, ROLE_IMAGE):
                        role, token, source = ROLE_IMAGE, 'extension:image', 'extension'
                    elif _extension_ok(url, ROLE_AUDIO):
                        role, token, source = ROLE_AUDIO, 'extension:audio', 'extension'
                    elif _extension_ok(url, ROLE_VIDEO):
                        unclassified_videos.append((col, url, coord))
                        continue
            coord['rule'] = 'role-token:' + str(source)
            if role in (ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO):
                if not _extension_ok(url, role):
                    anomalies.append({'block': 'references', 'row': row_index, 'col': col,
                                      'message': '%s 文件名命中但扩展名不符：%s'
                                                 % (ROLE_LABELS[role], url)})
                    continue
                references[role].append({'url': url, 'role': role, 'token': token,
                                         'filename': _filename(url), 'coord': coord})
            elif role == ROLE_TARGET:
                if not _extension_ok(url, role):
                    anomalies.append({'block': 'targets', 'row': row_index, 'col': col,
                                      'message': '目标视频扩展名不符：%s' % url})
                    continue
                targets.append({'url': url, 'role': role, 'token': token,
                                'filename': _filename(url), 'coord': coord})

    # 无表头纯哈希视频链接（如 human_1201/videos/<sha256>.mov/.mp4）：
    # 若尚未识别到目标视频，最后一个单条视频列优先作为目标视频，其余作为参考视频。
    if unclassified_videos:
        if not targets:
            by_col = {}
            for col, url, coord in unclassified_videos:
                by_col.setdefault(col, []).append((url, coord))
            single_cols = [c for c, items in by_col.items() if len(items) == 1]
            target_col = single_cols[-1] if single_cols else None
            for col, url, coord in unclassified_videos:
                if col == target_col:
                    coord['rule'] = 'role-token:extension-target'
                    targets.append({'url': url, 'role': ROLE_TARGET, 'token': 'extension:target',
                                    'filename': _filename(url), 'coord': coord})
                else:
                    coord['rule'] = 'role-token:extension-video'
                    references[ROLE_VIDEO].append({'url': url, 'role': ROLE_VIDEO, 'token': 'extension:video',
                                                   'filename': _filename(url), 'coord': coord})
        else:
            for col, url, coord in unclassified_videos:
                coord['rule'] = 'role-token:extension-video'
                references[ROLE_VIDEO].append({'url': url, 'role': ROLE_VIDEO, 'token': 'extension:video',
                                               'filename': _filename(url), 'coord': coord})

    # 文稿候选：通用信号评分；已知章节名只是加分项，跳过质检/审核意见列。
    candidates = []
    for col, value in enumerate(row):
        if _is_audit_header(_header_path(headers, col)):
            continue
        score, details = _manuscript_score(value)
        if score < 3:
            continue
        # 相邻两列内容都像文稿时，成对结构各加 1 分。
        neighbour = None
        for offset in (-1, 1):
            nc = col + offset
            if 0 <= nc < len(row):
                ns, _ = _manuscript_score(row[nc])
                if ns >= 2:
                    neighbour = nc
                    break
        if neighbour is not None:
            score += 1
            details['reasons'].append('相邻文稿列')
        coord = coord_of(col)
        coord['rule'] = 'manuscript-signals:' + '+'.join(details['reasons'])
        candidates.append({'col': col, 'text': str(value), 'coord': coord,
                           'hits': details['hits'], 'total': details['headings'],
                           'length': details['length'], 'score': score,
                           'reasons': details['reasons']})

    explicit_manuscripts = rules.get('manuscripts', {})
    machine = annotated = None
    ambiguous = False
    role_hint = ''
    for key in ('machine', 'annotated'):
        if key in explicit_manuscripts:
            col = explicit_manuscripts[key]
            if not (0 <= col < len(row)):
                raise IntakeError('%s 文稿列号超出本行范围。' % key)
            hit = next((c for c in candidates if c['col'] == col), None)
            if hit is None:
                score, details = _manuscript_score(row[col])
                hit = {'col': col, 'text': str(row[col]),
                       'coord': {**coord_of(col), 'rule': 'user-pick:column'},
                       'hits': details['hits'], 'total': details['headings'],
                       'length': details['length'], 'score': score,
                       'reasons': details['reasons'] + ['user-pick']}
                candidates.append(hit)
            hit = dict(hit)
            hit['coord'] = {**hit['coord'], 'rule': 'user-pick:column'}
            candidates = [c for c in candidates if c['col'] != col] + [hit]
            candidates.sort(key=lambda c: c['col'])
            if key == 'machine':
                machine = hit
            else:
                annotated = hit

    picked = {id(c) for c in (machine, annotated) if c is not None}
    if not picked:
        candidates.sort(key=lambda c: c['col'])
        # 结构化（多章节）文稿优先于普通长文本；恰好两篇高结构候选即配对，
        # 自然指令/提示等派生长文本只作为弱候选保留，不抢配对。
        structured = [c for c in candidates if c['total'] >= 2 or c['hits'] >= 2]
        pool = structured if structured else candidates
        if len(pool) == 2:
            machine, annotated = pool
        elif len(pool) == 1:
            # 单篇完整文稿统一顺位放入一稿（原稿参考），二稿留空；
            # 不阻塞，如需改作二稿（成稿）可点选调整。
            machine = pool[0]
            role_hint = ('仅识别到一篇完整文稿，已顺位放入一稿（原稿/机标参考）；'
                         '如实际为二稿（成稿），可点选调整。')
        elif len(pool) > 2:
            ambiguous = True
            anomalies.append({'block': 'manuscripts', 'row': row_index,
                              'col': pool[0]['col'],
                              'message': '识别到 %d 篇可靠文稿候选，请点选哪两篇是一稿/二稿。'
                                         % len(pool)})
        else:
            anomalies.append({'block': 'manuscripts', 'row': row_index, 'col': None,
                              'message': '未识别到可靠的文稿候选，请点选来源列。'})
    elif len(picked) == 1:
        # 用户已明确点选单篇归属：只有当还有另一篇可靠候选未指定时才算不确定。
        if len(candidates) > 1:
            ambiguous = True
            anomalies.append({'block': 'manuscripts', 'row': row_index, 'col': None,
                              'message': '还有文稿候选未指定，请点选另一篇或确认留空。'})

    if len(targets) > 1:
        anomalies.append({'block': 'targets', 'row': row_index,
                          'col': targets[1]['coord']['col'],
                          'message': '识别到 %d 条目标视频，已全部保留，请确认使用哪一条。'
                                     % len(targets)})
    elif not targets:
        anomalies.append({'block': 'targets', 'row': row_index, 'col': None,
                          'message': '未识别到目标视频；不影响参考素材与文稿预览、修改。'})

    sample_id, id_col = _pick_id(row, headers)
    if not sample_id:
        sample_id = 'row-%d' % (row_index + 1)
    from .identity import row_from_header
    header = headers[0][1] if headers else []
    count_cols = [i for i, name in enumerate(header)
                  if '素材数' in str(name).strip() and i < len(row)]
    count_raw = str(row[count_cols[0]]).strip() if len(count_cols) == 1 else ''
    raw_text = _row_tsv(row)
    # 唯一内部身份：同一行内容稳定复现，同样本不同内容/不同批次互不冲突。
    # sample_id 可能因识别放宽而变化，raw_text 才是内容的最终依据。
    uid_seed = '%s\x1f%s' % (sample_id, raw_text)
    r2v_uid = hashlib.sha1(uid_seed.encode('utf-8')).hexdigest()
    return {
        'task_id': '%s@%d' % (sample_id, row_index + 1),
        'r2v_uid': r2v_uid,
        'sample_id': sample_id,
        'row_index': row_index,
        'id_coord': coord_of(id_col) if id_col is not None else None,
        'raw_text': raw_text,
        'original_row': row_from_header(header, row),
        'declared_counts_raw': count_raw,
        'row': list(row),
        'references': references,
        'refs_summary': {role: len(items) for role, items in references.items()},
        'targets': targets,
        'manuscripts': {'machine': machine, 'annotated': annotated,
                        'ambiguous': ambiguous, 'candidates': candidates,
                        'role_hint': role_hint},
        'anomalies': anomalies,
        'declared_counts': declared_counts,
        'source_name': source_name,
    }


def parse_tasks(text, source_name='粘贴输入', tokens=None, rules=None,
                declared_counts=None, per_task_rules=None):
    """逐行解析：每条逻辑记录一个独立任务；表头只作辅助，不成任务。"""
    rows = _logical_rows(text)
    headers = []
    data_rows = list(enumerate(rows))
    if len(rows) >= 2:
        first, second = rows[0], rows[1]
        first_has_core = any(URL_RE.search(str(c)) or _is_manuscript(c) for c in first)
        second_has_core = any(URL_RE.search(str(c)) or _is_manuscript(c) for c in second)
        if not first_has_core and second_has_core and any(str(c).strip() for c in first):
            headers = [(0, first)]
            data_rows = list(enumerate(rows[1:], 1))
    tasks = []
    for row_index, row in data_rows:
        task_rules = dict(rules or {})
        if per_task_rules:
            task_rules = _merge_rules(task_rules, per_task_rules.get(str(row_index))
                                      or per_task_rules.get(row_index) or {})
        tasks.append(parse_row(row, row_index, headers=headers, tokens=tokens,
                               rules=task_rules, declared_counts=declared_counts,
                               source_name=source_name))
    return {'tasks': tasks, 'rows': [r for _, r in data_rows],
            'headers': [r for _, r in headers],
            'source_name': source_name, 'declared_counts': declared_counts}


def _merge_rules(base, extra):
    merged = dict(base)
    for key, value in (extra or {}).items():
        if key == 'manuscripts':
            merged[key] = {**(base.get('manuscripts') or {}), **value}
        elif key == 'references':
            merged[key] = {**(base.get('references') or {}), **value}
        elif key == 'targets':
            merged[key] = list(dict.fromkeys(list(base.get('targets') or []) + list(value)))
        else:
            merged[key] = value
    return merged


def parse_core(text, source_name='粘贴输入', tokens=None, declared_counts=None, rules=None):
    """兼容旧调用的聚合视图；主流程请用 parse_tasks。"""
    parsed = parse_tasks(text, source_name=source_name, tokens=tokens,
                         rules=rules, declared_counts=declared_counts)
    references = {ROLE_IMAGE: [], ROLE_AUDIO: [], ROLE_VIDEO: []}
    targets, anomalies = [], []
    candidates, machine, annotated = [], None, None
    ambiguous = False
    role_hint = ''
    for task in parsed['tasks']:
        for role, items in task['references'].items():
            references[role].extend(items)
        targets.extend(task['targets'])
        anomalies.extend(task['anomalies'])
        ms = task['manuscripts']
        ambiguous = ambiguous or ms['ambiguous']
        role_hint = role_hint or ms.get('role_hint', '')
        if len(ms['candidates']) > len(candidates):
            candidates = ms['candidates']
        if machine is None:
            machine = ms['machine']
        if annotated is None:
            annotated = ms['annotated']
    return {
        'references': references,
        'refs_summary': {role: len(items) for role, items in references.items()},
        'targets': targets,
        'manuscripts': {'machine': machine, 'annotated': annotated,
                        'ambiguous': ambiguous, 'candidates': candidates,
                        'role_hint': role_hint},
        'anomalies': anomalies,
        'rows': parsed['rows'],
        'headers': parsed['headers'],
        'source_name': source_name,
        'declared_counts': declared_counts,
    }


def preview_task(task):
    """单个任务的精简预览，只含 URL / 文本 / 异常，不含完整原始单元格。"""
    ms = task['manuscripts']
    header_of = {}
    for role, items in task['references'].items():
        for item in items:
            header_of[item['coord']['col']] = item['coord'].get('header', '')
    for item in task['targets']:
        header_of[item['coord']['col']] = item['coord'].get('header', '')
    for candidate in ms['candidates']:
        header_of[candidate['col']] = candidate['coord'].get('header', '')
    url_cells = []
    for col, value in enumerate(task.get('row') or []):
        urls = _urls_in_cell(value)
        if urls:
            url_cells.append({'col': col, 'header': header_of.get(col, ''),
                              'urls': urls[:4]})
    return {
        'task_id': task['task_id'], 'r2v_uid': task.get('r2v_uid', ''),
        'sample_id': task['sample_id'],
        'row': task['row_index'] + 1,
        'references': {role: [item['url'] for item in items]
                       for role, items in task['references'].items()},
        'counts': task['refs_summary'],
        'targets': [t['url'] for t in task['targets']],
        'machine': ms['machine']['text'] if ms['machine'] else '',
        'annotated': ms['annotated']['text'] if ms['annotated'] else '',
        'candidates': [{'col': c['col'], 'header': c['coord']['header'],
                        'text': c['text'][:120], 'score': c.get('score', 0)}
                       for c in ms['candidates']],
        'ambiguous': bool(ms.get('ambiguous')),
        'role_hint': ms.get('role_hint', ''),
        'url_cells': url_cells,
        'anomalies': task.get('anomalies') or task.get('last_anomalies') or [],
    }


def preview_core(parsed):
    """聚合视图的精简预览（兼容旧调用）。"""
    ms = parsed['manuscripts']
    return {
        'references': {role: [item['url'] for item in items]
                       for role, items in parsed['references'].items()},
        'counts': parsed['refs_summary'],
        'targets': [t['url'] for t in parsed['targets']],
        'machine': ms['machine']['text'] if ms['machine'] else '',
        'annotated': ms['annotated']['text'] if ms['annotated'] else '',
        'anomalies': parsed['anomalies'],
    }
