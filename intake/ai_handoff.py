"""每题 AI 交接文件（发给AI.txt）与参考图总览拼图（视频分析/参考图总览.jpg）。

设计目标：
- 让外部 AI（如 Antigravity / Claude / Codex）直接读取题目目录下几 KB 的 `发给AI.txt`
  与压缩后的 `视频分析/参考图总览.jpg`，避免去翻几 MB 的 `_r2v_batch_state.json`
  或逐张加载十几 MB 原图；
- 全程后台异步、按文件指纹缓存、异常静默降级，绝不阻塞前台审片与保存。
"""
import hashlib
import json
import math
import os
from pathlib import Path
import threading

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None
    ImageDraw = None

_IN_FLIGHT = set()
_LOCK = threading.Lock()
_ROLE_LABEL = {
    'target_video': '目标视频',
    'reference_image': '图片',
    'reference_video': '视频',
    'reference_audio': '音频',
}


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _resolve_task_dir(task, batch_dir, state=None):
    if not batch_dir or not task:
        return None
    dirname = None
    if state is not None and hasattr(state, 'task_dirname'):
        try:
            dirname = state.task_dirname(task)
        except Exception:
            dirname = None
    if not dirname:
        dirname = task.get('folder_name') or task.get('sample_id') or task.get('row') or ''
    if not dirname:
        return None
    path = Path(batch_dir) / str(dirname)
    return path if path.is_dir() else None


def _asset_local_path(task, asset, task_dir, state=None):
    rec = None
    if state is not None and hasattr(state, 'get_asset_record'):
        try:
            rec = state.get_asset_record(task, asset) or {}
        except Exception:
            rec = {}
    for candidate in (
        (rec or {}).get('path'),
        asset.get('local_path'),
        asset.get('path'),
        os.path.join(str(task_dir), (rec or {}).get('filename') or ''),
        os.path.join(str(task_dir), asset.get('filename') or ''),
        os.path.join(str(task_dir), asset.get('original_filename') or ''),
    ):
        if candidate and os.path.isfile(candidate):
            return Path(candidate)
    return None


def build_reference_contact_sheet(task, task_dir, state=None):
    """用 Pillow 生成 `<task_dir>/视频分析/参考图总览.jpg`，并检测完全重复参考图。"""
    if not task_dir or not Path(task_dir).is_dir():
        return None
    assets = [a for a in (task.get('assets') or []) if a.get('role') == 'reference_image']
    items = []
    for role_idx, asset in enumerate(assets, 1):
        local = _asset_local_path(task, asset, task_dir, state)
        if not local:
            continue
        try:
            st = local.stat()
        except OSError:
            continue
        items.append({
            'tag': '<图片%d>' % role_idx,
            'path': local,
            'name': local.name,
            'size': st.st_size,
            'mtime_ns': st.st_mtime_ns,
        })
    if not items:
        return None

    # 精确哈希查重
    by_hash = {}
    for item in items:
        try:
            digest = _file_sha256(item['path'])
        except OSError:
            digest = ''
        item['sha256'] = digest
        if digest:
            by_hash.setdefault(digest, []).append(item['tag'])
    duplicates = [tags for tags in by_hash.values() if len(tags) > 1]
    dup_tags = {tag for group in duplicates for tag in group}

    out_dir = Path(task_dir) / '视频分析'
    out_path = out_dir / '参考图总览.jpg'
    meta_path = out_dir / '.ref_contact_meta.json'
    fingerprint = [[it['tag'], it['name'], it['size'], it['mtime_ns']] for it in items]
    if out_path.is_file() and meta_path.is_file():
        try:
            cached = json.loads(meta_path.read_text(encoding='utf-8'))
            if cached.get('fingerprint') == fingerprint:
                return {'path': str(out_path), 'count': len(items), 'duplicates': duplicates}
        except Exception:
            pass

    if Image is None:
        return {'path': None, 'count': len(items), 'duplicates': duplicates}

    cols = min(3, len(items))
    rows = int(math.ceil(len(items) / cols))
    cell_w, cell_h, header_h, pad = 360, 260, 28, 12
    canvas_w = cols * cell_w + (cols + 1) * pad
    canvas_h = rows * (cell_h + header_h) + (rows + 1) * pad
    canvas = Image.new('RGB', (canvas_w, canvas_h), (244, 243, 239))
    draw = ImageDraw.Draw(canvas)

    for idx, item in enumerate(items):
        r, c = divmod(idx, cols)
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + header_h + pad)
        draw.rectangle([x0, y0, x0 + cell_w, y0 + header_h + cell_h],
                       fill=(255, 255, 255), outline=(210, 207, 200))
        is_dup = item['tag'] in dup_tags
        bar_bg = (253, 236, 231) if is_dup else (240, 239, 234)
        draw.rectangle([x0 + 1, y0 + 1, x0 + cell_w - 1, y0 + header_h], fill=bar_bg)
        dim_text = ''
        try:
            with Image.open(item['path']) as im:
                im = im.convert('RGB')
                dim_text = '%dx%d' % im.size
                im.thumbnail((cell_w - 8, cell_h - 8))
                tx = x0 + (cell_w - im.width) // 2
                ty = y0 + header_h + (cell_h - im.height) // 2
                canvas.paste(im, (tx, ty))
        except Exception:
            dim_text = 'read-err'
        label = '%s  %s%s' % (item['tag'], dim_text, '  [DUP]' if is_dup else '')
        draw.text((x0 + 8, y0 + 7), label, fill=(179, 50, 25) if is_dup else (36, 38, 41))

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_img = out_path.with_suffix('.tmp.jpg')
    canvas.save(tmp_img, format='JPEG', quality=84, optimize=True)
    tmp_img.replace(out_path)
    meta_path.write_text(json.dumps({'fingerprint': fingerprint, 'duplicates': duplicates},
                                    ensure_ascii=False), encoding='utf-8')
    return {'path': str(out_path), 'count': len(items), 'duplicates': duplicates}


def write_ai_handoff(task, batch_dir, state=None, quality_doc=None, contact_info=None):
    """在题目目录下原子写入精简的 `发给AI.txt`。"""
    task_dir = _resolve_task_dir(task, batch_dir, state)
    if not task_dir:
        return None

    sample_id = task.get('sample_id') or ''
    row = task.get('row') or ''
    project = (task.get('project') or 'r2v').upper()
    name = task.get('name') or ''
    lines = [
        '# 发给 AI 的题目摘要（由 PearCy 自动生成）',
        f'- 样本ID：{sample_id}',
        f'- 行号：{row}',
        f'- 项目类型：{project}',
    ]
    if name:
        lines.append(f'- 任务名：{name}')
    duration = task.get('duration')
    if duration:
        lines.append(f'- 目标视频实测时长：{duration} 秒')

    lines.append('')
    lines.append('## 本地附件与编号对应')
    role_counts = {}
    for asset in (task.get('assets') or []):
        role = asset.get('role') or ''
        kind = _ROLE_LABEL.get(role, role)
        if role == 'target_video':
            tag = '目标视频'
        else:
            role_counts[kind] = role_counts.get(kind, 0) + 1
            tag = f'<{kind}{role_counts[kind]}>'
        local = _asset_local_path(task, asset, task_dir, state)
        fname = local.name if local else (asset.get('original_filename') or '（未下载）')
        size_kb = f'{local.stat().st_size / 1024:.0f}KB' if local else '未就绪'
        lines.append(f'- {tag}：{fname}（{size_kb}）')

    if contact_info:
        if contact_info.get('path'):
            lines.append(f'- 参考图总览拼图：视频分析/参考图总览.jpg（共 {contact_info.get("count", 0)} 张）')
        if contact_info.get('duplicates'):
            dup_desc = '；'.join(' = '.join(g) for g in contact_info['duplicates'])
            lines.append(f'- ⚠️ 检测到完全重复参考图：{dup_desc}')

    try:
        from intake import video_analysis as _va
        va = _va.read_cached_analysis(task_dir)
    except Exception:
        va = None
    if isinstance(va, dict) and va.get('status') == 'ready':
        lines.append('')
        lines.append('## 视频分析缓存（视频分析/）')
        lines.append(
            f'- 目标视频参数：{va.get("duration", 0)}s / {va.get("fps", 0)}fps / '
            f'{va.get("width", 0)}x{va.get("height", 0)} / '
            f'{"含音轨" if va.get("has_audio") else "无音轨"}'
        )
        cuts = va.get('cuts') or []
        if cuts:
            lines.append('- 自动切镜秒数：' + ', '.join(f'{c}s' for c in cuts))
        else:
            lines.append('- 自动切镜秒数：无明显硬切（单镜头或渐变）')
        lines.append('- 切镜数据：视频分析/切镜时间.json')
        if va.get('overview_sheet'):
            lines.append(
                f'- 全片总览图：{va["overview_sheet"]}（{va.get("overview_frames", 0)} 帧，步长 {va.get("overview_step_sec", 1.0)}s）'
            )
        if va.get('audio_wav'):
            lines.append(f'- 完整音轨：{va["audio_wav"]}')
        fine = va.get('fine_3fps') or {}
        if fine.get('frames'):
            lines.append(f'- 3fps 细查帧：视频分析/全片细查_3fps/（共 {fine["frames"]} 帧）')
    transcript_path = task_dir / '视频分析' / '音轨转写.txt'
    if transcript_path.is_file():
        try:
            tr = transcript_path.read_text(encoding='utf-8').strip()
            if tr:
                lines += ['', '## 离线台词转写（视频分析/音轨转写.txt）', tr]
        except OSError:
            pass

    machine = (task.get('machine_annotation') or '').strip()
    if machine:
        lines += ['', '## 机标原文', machine]

    if project == 'T2V':
        markc = task.get('mark_c_sections') or {}
        if any(str(v or '').strip() for v in markc.values()):
            lines += ['', '## 标注原稿（T2V 六栏）']
            for sec in ('基调', '场景', '主体', '画面元素', '总结', '自然指令'):
                lines.append(f'### {sec}\n{markc.get(sec) or ""}')
    else:
        caption = (task.get('existing_caption') or '').strip()
        if caption:
            lines += ['', '## 标注原稿', caption]

    q_text = ''
    q_opinion = ''
    if isinstance(quality_doc, dict):
        q_text = str(quality_doc.get('text') or '').strip()
        q_opinion = str(quality_doc.get('opinion') or '').strip()
    elif isinstance(task.get('quality_document'), dict):
        q_text = str(task['quality_document'].get('text') or '').strip()
        q_opinion = str(task['quality_document'].get('opinion') or '').strip()
    if not q_opinion and task.get('t2v_quality_opinion'):
        q_opinion = str(task.get('t2v_quality_opinion') or '').strip()

    if q_text:
        lines += ['', '## 当前质检稿', q_text]
    if q_opinion:
        lines += ['', '## 历史质检返修意见', q_opinion]

    out_path = task_dir / '发给AI.txt'
    tmp_path = task_dir / '.发给AI.txt.tmp'
    tmp_path.write_text('\n'.join(lines).rstrip() + '\n', encoding='utf-8')
    tmp_path.replace(out_path)
    return str(out_path)


def refresh_task_handoff_async(task, batch_dir, state=None, quality_doc=None):
    """后台非阻塞刷新该题的参考图总览拼图与发给AI.txt。"""
    task_dir = _resolve_task_dir(task, batch_dir, state)
    if not task_dir:
        return
    key = str(task_dir)
    with _LOCK:
        if key in _IN_FLIGHT:
            return
        _IN_FLIGHT.add(key)

    def _run():
        try:
            contact = build_reference_contact_sheet(task, task_dir, state)
            write_ai_handoff(task, batch_dir, state, quality_doc=quality_doc, contact_info=contact)
            try:
                import time as _time
                # 切题瞬间优先让前台播放器秒开视频首帧，后台抽帧延后 1.2s 低优静默启动
                _time.sleep(1.2)
                from intake import video_analysis as _va
                def _after_video(res):
                    if isinstance(res, dict) and res.get('status') == 'ready':
                        write_ai_handoff(task, batch_dir, state, quality_doc=quality_doc, contact_info=contact)
                _va.refresh_video_analysis_async(
                    task, batch_dir, state=state, include_fine_3fps=False, on_done=_after_video,
                )
            except Exception:
                pass
        except Exception:
            pass
        finally:
            with _LOCK:
                _IN_FLIGHT.discard(key)

    threading.Thread(target=_run, daemon=True).start()
