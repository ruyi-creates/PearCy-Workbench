"""无表头项目模板：把「列 → 字段」的确认结果存成可复用模板（v4.7.0）。

设计要点（对应交接包第三节）：
- 用户日常横向复制数据行，不复制表头。识别靠内容特征推荐，确认过的映射才是正式依据；
- 模板含：模板 ID/版本、项目名、R2V/T2V、输入结构签名、字段映射、输出字段顺序；
- 签名匹配只用于「推荐」，唯一命中且结构完全一致才自动套用；有歧义就要求确认；
- 不做任何猜测：列数变化、必需字段为空、多个候选一律返回需要确认，不写入任务；
- 同一表格后续批次与模板签名一致时不再反复确认。

模板存放在固定数据目录，不写死绝对路径，可导入导出。
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path

from client_paths import data_dir

STORE = 'project_templates.json'
FIELDS = ('sample_id', 'target', 'image', 'audio', 'video',
          'instruction', 'annotation', 'caption', 'count')
REQUIRED = {'r2v': ('sample_id', 'target'), 't2v': ('sample_id', 'target')}
_COUNT_RE = re.compile(r'^\s*\d+\s*/\s*\d+\s*/\s*\d+\s*$')
_URL_RE = re.compile(r'https?://', re.I)

def _path():
    return data_dir() / STORE

def _read():
    """宽松读取，供列表/匹配使用：坏文件当空库，不抛错、不写入。"""
    try:
        data = json.loads(_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}

def _read_strict():
    """写入前的严格读取：库文件损坏时拒绝继续，避免把其余模板一起冲掉。

    同时把损坏文件另存一份 .broken-<时间戳>，原件保持不动，便于人工找回。
    """
    path = _path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        spare = _park_broken(path)
        raise ValueError('模板库文件无法读取（%s）。为避免覆盖其它已保存模板，本次未写入；'
                         '原文件已保留%s，可先备份或手动修复后再保存。'
                         % (exc, ('，另存为 %s' % spare.name) if spare else ''))
    if not isinstance(data, dict):
        spare = _park_broken(path)
        raise ValueError('模板库文件结构异常（应为字典）。为避免覆盖其它已保存模板，本次未写入%s。'
                         % (('；已另存为 %s' % spare.name) if spare else ''))
    return {k: v for k, v in data.items() if isinstance(v, dict)}

def _park_broken(path):
    try:
        import shutil
        spare = path.with_name('%s.broken-%s' % (path.name, time.strftime('%Y%m%d%H%M%S')))
        shutil.copy2(path, spare)
        return spare
    except OSError:
        return None

def _write(value):
    path = _path()
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    if path.exists():
        try:
            import shutil
            shutil.copy2(path, path.with_suffix('.bak'))
        except OSError:
            pass
    os.replace(temporary, path)

def list_templates():
    return sorted(_read().values(), key=lambda t: (t.get('project', ''), t.get('name', '')))

def get(template_id):
    return _read().get(str(template_id))

def delete(template_id):
    data = _read_strict()
    if str(template_id) not in data:
        raise ValueError('模板不存在')
    data.pop(str(template_id))
    _write(data)
    return True

def rename(template_id, name):
    name = str(name or '').strip()
    if not name:
        raise ValueError('格式名称不能为空')
    data = _read_strict()
    if template_id not in data:
        raise ValueError('模板不存在')
    data[template_id]['name'] = name
    _write(data)


def signature(rows):
    """从真实数据行提取内容特征：列数、URL 列、计数列、每列是否长文本。

    注意：url_cols / count_cols / long_cols 随内容变化（同一列这次多一个链接、
    正文超过 60 字都会变），只能用于「推荐/排序」，不能当作结构一致性的判据。
    判断结构是否仍然兼容请用 assert_compatible()，它只看列数与映射范围。
    """
    clean = [r for r in rows if r and any(str(c).strip() for c in r)]
    if not clean:
        raise ValueError('没有可识别的内容')
    ncols = max(len(r) for r in clean)
    url_cols, count_cols, long_cols = [], [], []
    for i in range(ncols):
        values = [str(r[i]) if i < len(r) else '' for r in clean]
        if any(_URL_RE.search(v) for v in values):
            url_cols.append(i)
        if any(_COUNT_RE.match(v) for v in values):
            count_cols.append(i)
        if any(len(v.strip()) > 60 for v in values):
            long_cols.append(i)
    return {'columns': ncols, 'url_cols': url_cols,
            'count_cols': count_cols, 'long_cols': long_cols}

def fingerprint(sig):
    text = json.dumps(sig, sort_keys=True)
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]

def _column_has_link(rows, index):
    clean = [r for r in rows if r and any(str(c).strip() for c in r)]
    for r in clean:
        if index < len(r) and _URL_RE.search(str(r[index])):
            return True
    return False

def match(rows, project=None):
    """推荐模板。返回 (template|None, reason)。

    两级匹配：内容特征与列数都一致算「精确命中」；否则退化为「列数一致且
    target 列确有链接、且唯一」。
    内容特征（链接/计数/长文）会随批次内容变化，只作为排序依据，不能要求相等；
    多个候选一律返回 None 并说明歧义，宁可让用户确认一次也不猜。
    """
    try:
        sig = signature(rows)
    except ValueError as exc:
        return None, str(exc)
    pool = [t for t in list_templates()
            if isinstance(t.get('signature'), dict)
            and (project is None or t.get('project') == project)]
    hits = [t for t in pool if t['signature'] == sig]
    if len(hits) == 1:
        return hits[0], '结构与已保存模板「%s」一致' % hits[0].get('name', hits[0].get('id'))
    if len(hits) > 1:
        return None, '有 %d 个模板结构相同（%s），请先选定项目格式' % (
            len(hits), '、'.join(t.get('name', t.get('id', '')) for t in hits))
    same_width = []
    for t in pool:
        if t['signature'].get('columns') != sig['columns']:
            continue
        target = (t.get('mapping') or {}).get('target')
        if not isinstance(target, int):
            continue
        # 参考列这次全空是正常素材组合，只确认目标视频列仍然指向真有链接的那一列。
        from .parser import named_media
        if not _column_has_link(rows, target) and not all(named_media(row) for row in rows):
            continue
        same_width.append(t)
    if len(same_width) == 1:
        return same_width[0], ('列数与已保存模板「%s」一致，目标视频列也对得上'
                              '（本批参考素材组合与上次不同，属正常），将按该模板导入'
                              % same_width[0].get('name', same_width[0].get('id')))
    if len(same_width) > 1:
        return None, '有 %d 个模板列数相同（%s），请先选定项目格式' % (
            len(same_width), '、'.join(t.get('name', t.get('id', '')) for t in same_width))
    return None, '没有匹配的已保存模板，需要确认字段对应'

def assert_compatible(template, rows):
    """导入前核对「结构」是否仍然可用，不比较内容特征。

    只校验三件事：
    1. 列数与模板保存时一致（增列/删列/尾列被合并都会命中）；
    2. 模板里的每个列号都落在当前列数范围内（列重排后越界能立刻发现）；
    3. 必需字段仍在映射里。

    链接数、素材计数、正文长度这些会随内容变化，不能作为拒绝理由，
    否则同一项目换个批次就会被误拦（v4.7.2 修复）。
    """
    if not isinstance(template, dict):
        raise ValueError('模板不存在，请重新选择项目格式')
    expected = template.get('signature')
    if not isinstance(expected, dict) or not isinstance(expected.get('columns'), int):
        raise ValueError('模板缺少结构签名，请重新确认字段对应')
    actual = signature(rows)
    name = template.get('name', template.get('id', '未命名'))
    if actual['columns'] != expected['columns']:
        raise ValueError(
            '当前粘贴内容有 %d 列，模板「%s」保存时是 %d 列；'
            '为避免错列导入，请点「检查字段对应」确认后再导入。'
            % (actual['columns'], name, expected['columns']))
    mapping = template.get('mapping')
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError('模板缺少字段映射，请重新确认字段对应')
    ncols = actual['columns']
    outside = []
    for key, value in mapping.items():
        for item in (value if isinstance(value, list) else [value]):
            if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item < ncols:
                outside.append('%s → 第 %s 列' % (key, item))
    if outside:
        raise ValueError(
            '模板里的列号超出了当前内容的 %d 列（%s）；列可能被删掉或重排，'
            '请点「检查字段对应」重新指定。' % (ncols, '、'.join(outside)))
    project = template.get('project') if template.get('project') in ('r2v', 't2v') else 'r2v'
    missing = [f for f in REQUIRED[project] if f not in mapping]
    if missing:
        raise ValueError('模板缺少必要字段映射：%s；请重新确认字段对应' % '、'.join(missing))
    clean = [r for r in rows if r and any(str(c).strip() for c in r)]
    # 角色抽查只针对目标视频列：它决定本题主视频，没有链接一定是列不对。
    # 参考图片/音频/视频列允许整列为空——「本批只有图片」或「本批只有视频」是
    # 正常素材组合，不是列错位（v4.7.3 修复：不再因为参考列空而整批拒绝）。
    from .parser import named_media
    media_identified = all(named_media(row) is not None for row in clean)
    for key in (() if media_identified else ('target',)):
        if key not in mapping:
            continue
        for index in (mapping[key] if isinstance(mapping[key], list) else [mapping[key]]):
            if not isinstance(index, int):
                continue
            values = [str(r[index]) if index < len(r) else '' for r in clean]
            if not any(_URL_RE.search(value) for value in values):
                raise ValueError(
                    '模板里「%s」对应第 %d 列，但这次这一列没有任何链接；'
                    '列可能被重排或删掉，请点「检查字段对应」重新指定。'
                    % (key, index + 1))
    # A saved caption column may be empty during annotation and filled during QC.
    # Keep its mapping so both workflows reuse the same template.
    for key in ('instruction', 'annotation'):
        if key not in mapping:
            continue
        index = mapping[key]
        if not isinstance(index, int):
            continue
        values = [str(r[index]) if index < len(r) else '' for r in clean]
        if not any(value.strip() for value in values):
            raise ValueError(
                '模板里「%s」对应第 %d 列，但这次这一列是空的；'
                '请点「检查字段对应」确认列没有错位。' % (key, index + 1))
    return True


def preview(rows, limit=12):
    """返回列预览：真实内容开头、链接数量、是否长文本。不返回整段原文。"""
    clean = [r for r in rows if r and any(str(c).strip() for c in r)]
    if not clean:
        return []
    ncols = max(len(r) for r in clean)
    out = []
    for i in range(ncols):
        values = [str(r[i]) if i < len(r) else '' for r in clean]
        nonempty = [v for v in values if v.strip()]
        sample = nonempty[0].strip().replace('\n', ' ') if nonempty else ''
        out.append({
            'index': i,
            'label': '第%d列' % (i + 1),
            'filled': len(nonempty),
            'rows': len(clean),
            'links': sum(len(_URL_RE.findall(v)) for v in nonempty),
            'head': sample[:80],
            'long': any(len(v.strip()) > 60 for v in nonempty),
            'has_count': any(_COUNT_RE.match(v) for v in values),
            'samples': [v.strip().replace('\n', ' ')[:120] for v in nonempty[:8]],
        })
    return out

def _normalize_mapping(mapping, ncols):
    if not isinstance(mapping, dict):
        raise ValueError('字段映射格式无效')
    out = {}
    for key in FIELDS:
        value = mapping.get(key)
        if value is None or value == '':
            continue
        if key in ('image', 'audio', 'video'):
            if isinstance(value, int):
                value = [value]
            if not isinstance(value, list):
                raise ValueError('参考列映射必须是列号或列号数组')
            cleaned = []
            for item in value:
                if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item < ncols:
                    raise ValueError('参考列号超出范围：%r' % (item,))
                if item not in cleaned:
                    cleaned.append(item)
            if cleaned:
                out[key] = cleaned
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < ncols:
            raise ValueError('%s 的列号超出范围' % key)
        out[key] = value
    used = []
    for key in ('sample_id', 'target', 'instruction', 'annotation', 'caption', 'count'):
        if key in out:
            used.append(out[key])
    for key in ('image', 'audio', 'video'):
        used.extend(out.get(key, []))
    if len(used) != len(set(used)):
        raise ValueError('同一列被映射到多个字段，请检查')
    return out

def save_template(name, project, mapping, rows, template_id=None, output_order=None):
    name = (name or '').strip()
    if not name:
        raise ValueError('请填写项目/模板名称')
    if project not in ('r2v', 't2v'):
        raise ValueError('项目必须为 r2v 或 t2v')
    sig = signature(rows)
    clean = _normalize_mapping(mapping, sig['columns'])
    missing = [f for f in REQUIRED[project] if f not in clean]
    if missing:
        raise ValueError('缺少必要字段映射：%s' % '、'.join(missing))
    data = _read_strict()
    identifier = template_id or ('tpl-' + hashlib.sha1(
        ('%s|%s' % (name, time.time())).encode()).hexdigest()[:10])
    previous = data.get(identifier, {})
    record = {
        'id': identifier,
        'name': name,
        'project': project,
        'version': int(previous.get('version', 0)) + 1,
        'signature': sig,
        'fingerprint': fingerprint(sig),
        'mapping': clean,
        'output_order': output_order or list(clean.keys()),
        'updated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    data[identifier] = record
    _write(data)
    return record

def export_template(template_id):
    record = get(template_id)
    if not record:
        raise ValueError('模板不存在')
    return json.dumps(record, ensure_ascii=False, indent=2)

def import_template(payload):
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            raise ValueError('模板 JSON 无法解析')
    if not isinstance(payload, dict):
        raise ValueError('模板格式无效')
    mapping = payload.get('mapping')
    sig = payload.get('signature')
    if not isinstance(mapping, dict) or not isinstance(sig, dict):
        raise ValueError('模板缺少 mapping 或 signature')
    if not isinstance(sig.get('columns'), int):
        raise ValueError('模板结构签名缺少列数')
    clean = _normalize_mapping(mapping, sig['columns'])
    project = payload.get('project') if payload.get('project') in ('r2v', 't2v') else 'r2v'
    missing = [f for f in REQUIRED[project] if f not in clean]
    if missing:
        raise ValueError('模板缺少必要字段映射：%s' % '、'.join(missing))
    data = _read_strict()
    identifier = str(payload.get('id') or ('tpl-' + hashlib.sha1(
        json.dumps(payload, sort_keys=True).encode()).hexdigest()[:10]))
    record = {
        'id': identifier,
        'name': (payload.get('name') or '导入模板').strip(),
        'project': project,
        'version': int(payload.get('version') or 1),
        'signature': {k: sig.get(k) for k in ('columns', 'url_cols', 'count_cols', 'long_cols')},
        'fingerprint': fingerprint({k: sig.get(k) for k in ('columns', 'url_cols', 'count_cols', 'long_cols')}),
        'mapping': clean,
        'output_order': payload.get('output_order') or list(clean.keys()),
        'updated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    data[identifier] = record
    _write(data)
    return record

def layout_from_mapping(mapping, project):
    """把确认过的映射转成 parser._build_task 需要的布局字典。"""
    image = mapping.get('image')
    audio = mapping.get('audio')
    video = mapping.get('video')
    base = {
        'id': '项目模板（已确认映射）',
        'key': 't2v-template' if project == 't2v' else 'r2v-template',
        'sample_id': mapping['sample_id'],
        'task_type': None, 'source_pool': None, 'duration': None,
        'count': mapping.get('count'),
        'image': image[0] if isinstance(image, list) and image else None,
        'audio': audio[0] if isinstance(audio, list) and audio else None,
        'video': video[0] if isinstance(video, list) and video else None,
        'target': mapping['target'],
        'instruction': mapping.get('instruction'),
        'annotation': mapping.get('annotation'),
        'caption': mapping.get('caption'),
        'ignored_from': None,
        'extra_reference_cols': {'image': image or [], 'audio': audio or [], 'video': video or []},
    }
    if project == 't2v':
        base.update({'key': 't2v-template', 'instruction': None})
    return base
