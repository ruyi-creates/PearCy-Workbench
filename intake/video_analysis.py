"""本地媒体预处理模块：生成 `<task_dir>/视频分析/` 缓存产物。

产物清单（一次生成，按目标视频文件指纹缓存复用）：
- `切镜时间.json`：时长、帧率、分辨率、是否有音轨、自动切镜秒数列表
- `全片总览_1fps.jpg`：带秒数水印的 1fps（超长视频自动降采样）总览拼图
- `音轨.wav`：完整 16kHz 单声道 WAV 音轨（仅当目标视频含音轨时生成）
- `全片细查_3fps/`：按需触发的 3fps 细查帧目录（默认不随切题自动抽帧，避免占满磁盘与 CPU）

设计原则：
- 全程后台单并发信号量 + 同目录去重，绝不阻塞前台切题或抢占视频播放解码；
- 找不到 ffmpeg/ffprobe、坏视频、无音轨、超时均优雅降级，绝不抛未捕获异常；
- 所有产物先写 `.tmp` 再 `os.replace` 原子落盘，避免半截坏文件。
"""
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None
    ImageDraw = None

from intake import preview as _preview

_RUN_SEM = threading.Semaphore(1)
_LOCK = threading.Lock()
_IN_FLIGHT = set()
_PTS_RE = re.compile(r'pts_time:(\d+(?:\.\d+)?)')


def _find_ffmpeg():
    return _preview._find_media_binary('ffmpeg')


def _find_ffprobe():
    return _preview._find_media_binary('ffprobe')


def _low_priority_preexec():
    try:
        os.nice(10)
    except Exception:
        pass


def _subprocess_kwargs(timeout=60, low_priority=True):
    kwargs = {
        'stdout': subprocess.PIPE,
        'stderr': subprocess.PIPE,
        'timeout': timeout,
        'check': False,
    }
    if os.name == 'nt':
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        if low_priority:
            flags |= getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0x00004000)
        kwargs['creationflags'] = flags
    elif low_priority and hasattr(os, 'nice'):
        kwargs['preexec_fn'] = _low_priority_preexec
    return kwargs


def _ffmpeg_decode_prefix(ffmpeg):
    cmd = [ffmpeg, '-hide_banner', '-nostdin', '-threads', '2']
    if os.uname().sysname == 'Darwin' if hasattr(os, 'uname') else False:
        cmd += ['-hwaccel', 'auto']
    return cmd


def _parse_fps(rate_str):
    if not rate_str or rate_str in ('0/0', 'N/A'):
        return 0.0
    if '/' in rate_str:
        num, den = rate_str.split('/', 1)
        try:
            n, d = float(num), float(den)
            return round(n / d, 3) if d else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return 0.0


def _atomic_write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


def _fmt_sec(sec):
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = sec - m * 60
    if abs(s - round(s)) < 0.05:
        return '%02d:%02d' % (m, int(round(s)))
    return '%02d:%04.1f' % (m, s)


def probe_video(video_path):
    """用 ffprobe 读取目标视频基础元信息。失败返回 None。"""
    ffprobe = _find_ffprobe()
    if not ffprobe or not video_path or not os.path.isfile(video_path):
        return None
    cmd = [
        ffprobe, '-v', 'quiet', '-print_format', 'json',
        '-show_format', '-show_streams', str(video_path),
    ]
    try:
        proc = subprocess.run(cmd, **_subprocess_kwargs(timeout=15))
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    try:
        payload = json.loads((proc.stdout or b'').decode('utf-8', errors='replace') or '{}')
    except Exception:
        return None
    streams = payload.get('streams') or []
    fmt = payload.get('format') or {}
    v_stream = next((s for s in streams if s.get('codec_type') == 'video'), None)
    a_stream = next((s for s in streams if s.get('codec_type') == 'audio'), None)
    if not v_stream:
        return None
    raw_dur = v_stream.get('duration') or fmt.get('duration') or 0
    try:
        duration = round(max(0.0, float(raw_dur)), 3)
    except (TypeError, ValueError):
        duration = 0.0
    fps = _parse_fps(v_stream.get('avg_frame_rate') or v_stream.get('r_frame_rate') or '')
    return {
        'duration': duration,
        'fps': fps,
        'width': int(v_stream.get('width') or 0),
        'height': int(v_stream.get('height') or 0),
        'codec': str(v_stream.get('codec_name') or ''),
        'has_audio': bool(a_stream),
    }


def detect_scene_cuts(video_path, threshold=0.32, timeout=45):
    """用 ffmpeg scene filter 检测自动切镜秒数列表。"""
    ffmpeg = _find_ffmpeg()
    if not ffmpeg or not video_path or not os.path.isfile(video_path):
        return []
    cmd = _ffmpeg_decode_prefix(ffmpeg) + [
        '-i', str(video_path),
        '-vf', "scale='min(480,iw)':-2,select='gt(scene,%.2f)',showinfo" % float(threshold),
        '-an', '-f', 'null', '-',
    ]
    try:
        proc = subprocess.run(cmd, **_subprocess_kwargs(timeout=timeout))
    except Exception:
        return []
    stderr = (proc.stderr or b'').decode('utf-8', errors='replace')
    cuts = []
    for match in _PTS_RE.finditer(stderr):
        try:
            t = round(float(match.group(1)), 2)
        except ValueError:
            continue
        if t <= 0.1:
            continue
        if not cuts or (t - cuts[-1]) >= 0.35:
            cuts.append(t)
    return cuts


def build_overview_sheet(video_path, out_path, duration=0.0, max_frames=60, thumb_w=320, cols=5, timeout=60):
    """抽帧并拼合带秒数水印的 `全片总览_1fps.jpg`。"""
    ffmpeg = _find_ffmpeg()
    if not ffmpeg or Image is None or not video_path or not os.path.isfile(video_path):
        return None
    dur = max(0.0, float(duration or 0.0))
    step = 1.0 if dur <= max_frames or dur <= 0 else round(dur / float(max_frames), 2)
    fps_expr = '1' if step <= 1.0 else ('1/%.2f' % step)

    tmp_dir = tempfile.mkdtemp(prefix='pearcy_overview_')
    try:
        pattern = os.path.join(tmp_dir, 'f_%04d.jpg')
        cmd = _ffmpeg_decode_prefix(ffmpeg) + [
            '-y', '-i', str(video_path),
            '-an', '-vf', 'fps=%s,scale=%d:-2' % (fps_expr, int(thumb_w)),
            '-frames:v', str(int(max_frames)),
            '-q:v', '4', pattern,
        ]
        proc = subprocess.run(cmd, **_subprocess_kwargs(timeout=timeout))
        if proc.returncode != 0:
            return None
        frame_files = sorted(Path(tmp_dir).glob('f_*.jpg'))
        if not frame_files:
            return None

        with Image.open(frame_files[0]) as first:
            tile_w, tile_h = first.size
        tile_w = max(64, tile_w)
        tile_h = max(48, tile_h)
        pad = 8
        label_h = 22
        actual_cols = min(cols, len(frame_files))
        rows = math.ceil(len(frame_files) / float(actual_cols))
        canvas_w = pad + actual_cols * (tile_w + pad)
        canvas_h = pad + rows * (tile_h + label_h + pad)
        canvas = Image.new('RGB', (canvas_w, canvas_h), (245, 244, 240))
        draw = ImageDraw.Draw(canvas)

        for idx, fpath in enumerate(frame_files):
            r, c = divmod(idx, actual_cols)
            x = pad + c * (tile_w + pad)
            y = pad + r * (tile_h + label_h + pad)
            try:
                with Image.open(fpath) as im:
                    frame = im.convert('RGB')
                    if frame.size != (tile_w, tile_h):
                        frame = frame.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
                    canvas.paste(frame, (x, y))
            except Exception:
                continue
            sec = idx * step
            stamp = '%s (%.1fs)' % (_fmt_sec(sec), sec) if step != 1.0 else ('%s (%ds)' % (_fmt_sec(sec), idx))
            draw.rectangle([x, y + tile_h, x + tile_w, y + tile_h + label_h], fill=(32, 34, 42))
            draw.text((x + 6, y + tile_h + 4), stamp, fill=(245, 244, 240))

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = out_path.with_suffix('.tmp.jpg')
        canvas.save(tmp_out, format='JPEG', quality=84, optimize=True)
        os.replace(tmp_out, out_path)
        return {'path': str(out_path), 'frames': len(frame_files), 'step_sec': step}
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _compose_overview_sheet_from_frames(frame_files, out_path, step, cols=5):
    if not frame_files or Image is None:
        return None
    with Image.open(frame_files[0]) as first:
        tile_w, tile_h = first.size
    tile_w = max(64, tile_w)
    tile_h = max(48, tile_h)
    pad = 8
    label_h = 22
    actual_cols = min(cols, len(frame_files))
    rows = math.ceil(len(frame_files) / float(actual_cols))
    canvas_w = pad + actual_cols * (tile_w + pad)
    canvas_h = pad + rows * (tile_h + label_h + pad)
    canvas = Image.new('RGB', (canvas_w, canvas_h), (245, 244, 240))
    draw = ImageDraw.Draw(canvas)

    for idx, fpath in enumerate(frame_files):
        r, c = divmod(idx, actual_cols)
        x = pad + c * (tile_w + pad)
        y = pad + r * (tile_h + label_h + pad)
        try:
            with Image.open(fpath) as im:
                frame = im.convert('RGB')
                if frame.size != (tile_w, tile_h):
                    frame = frame.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
                canvas.paste(frame, (x, y))
        except Exception:
            continue
        sec = idx * step
        stamp = '%s (%.1fs)' % (_fmt_sec(sec), sec) if step != 1.0 else ('%s (%ds)' % (_fmt_sec(sec), idx))
        draw.rectangle([x, y + tile_h, x + tile_w, y + tile_h + label_h], fill=(32, 34, 42))
        draw.text((x + 6, y + tile_h + 4), stamp, fill=(245, 244, 240))

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_suffix('.tmp.jpg')
    canvas.save(tmp_out, format='JPEG', quality=84, optimize=True)
    os.replace(tmp_out, out_path)
    return {'path': str(out_path), 'frames': len(frame_files), 'step_sec': step}


def _single_pass_cuts_and_overview(video_path, out_path, duration=0.0, threshold=0.32, max_frames=60, thumb_w=320, cols=5, timeout=75):
    """一次解码同时产出自动切镜秒数与 1fps 全片总览拼图，大幅降低 4K 视频后台 CPU 抢占。"""
    ffmpeg = _find_ffmpeg()
    if not ffmpeg or Image is None or not video_path or not os.path.isfile(video_path):
        return None
    dur = max(0.0, float(duration or 0.0))
    step = 1.0 if dur <= max_frames or dur <= 0 else round(dur / float(max_frames), 2)
    fps_expr = '1' if step <= 1.0 else ('1/%.2f' % step)
    tmp_dir = tempfile.mkdtemp(prefix='pearcy_singlepass_')
    try:
        pattern = os.path.join(tmp_dir, 'f_%04d.jpg')
        fc = (
            "[0:v]scale='min(480,iw)':-2,split=2[sc][ov];"
            "[sc]select='gt(scene,%.2f)',showinfo[sc_out];"
            "[ov]fps=%s,scale=%d:-2[ov_out]"
        ) % (float(threshold), fps_expr, int(thumb_w))
        cmd = _ffmpeg_decode_prefix(ffmpeg) + [
            '-y', '-i', str(video_path),
            '-filter_complex', fc,
            '-map', '[sc_out]', '-an', '-f', 'null', '-',
            '-map', '[ov_out]', '-an', '-frames:v', str(int(max_frames)), '-q:v', '4', pattern,
        ]
        proc = subprocess.run(cmd, **_subprocess_kwargs(timeout=timeout))
        if proc.returncode != 0:
            return None
        stderr = (proc.stderr or b'').decode('utf-8', errors='replace')
        cuts = []
        for match in _PTS_RE.finditer(stderr):
            try:
                t = round(float(match.group(1)), 2)
            except ValueError:
                continue
            if t <= 0.1:
                continue
            if not cuts or (t - cuts[-1]) >= 0.35:
                cuts.append(t)
        frame_files = sorted(Path(tmp_dir).glob('f_*.jpg'))
        overview = _compose_overview_sheet_from_frames(frame_files, out_path, step, cols=cols)
        if not overview:
            return None
        return cuts, overview
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def extract_audio_wav(video_path, out_path, timeout=45):
    """提取 16kHz 单声道 WAV 音轨（原子落盘）。"""
    ffmpeg = _find_ffmpeg()
    if not ffmpeg or not video_path or not os.path.isfile(video_path):
        return None
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_suffix('.tmp.wav')
    cmd = [
        ffmpeg, '-hide_banner', '-nostdin', '-y', '-i', str(video_path),
        '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(tmp_out),
    ]
    try:
        proc = subprocess.run(cmd, **_subprocess_kwargs(timeout=timeout))
        if proc.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 44:
            os.replace(tmp_out, out_path)
            return str(out_path)
    except Exception:
        pass
    try:
        if tmp_out.exists():
            tmp_out.unlink()
    except OSError:
        pass
    return None


def extract_fine_frames_3fps(video_path, out_dir, duration=0.0, max_frames=240, thumb_w=480, timeout=90):
    """按需抽取 3fps 细查帧到 `<task_dir>/视频分析/全片细查_3fps/`。"""
    ffmpeg = _find_ffmpeg()
    if not ffmpeg or not video_path or not os.path.isfile(video_path):
        return None
    out_dir = Path(out_dir)
    dur = max(0.0, float(duration or 0.0))
    fps = 3.0 if (dur <= 0 or dur * 3.0 <= max_frames) else round(max_frames / dur, 2)
    fps = max(0.5, fps)

    tmp_dir = tempfile.mkdtemp(prefix='pearcy_fine3fps_')
    try:
        pattern = os.path.join(tmp_dir, 'raw_%04d.jpg')
        cmd = _ffmpeg_decode_prefix(ffmpeg) + [
            '-y', '-i', str(video_path),
            '-an', '-vf', 'fps=%.2f,scale=%d:-2' % (fps, int(thumb_w)),
            '-frames:v', str(int(max_frames)),
            '-q:v', '4', pattern,
        ]
        proc = subprocess.run(cmd, **_subprocess_kwargs(timeout=timeout))
        if proc.returncode != 0:
            return None
        raw_files = sorted(Path(tmp_dir).glob('raw_*.jpg'))
        if not raw_files:
            return None
        out_dir.mkdir(parents=True, exist_ok=True)
        for old in out_dir.glob('*.jpg'):
            try:
                old.unlink()
            except OSError:
                pass
        for idx, src in enumerate(raw_files):
            sec = idx / fps
            dst = out_dir / ('%04d_%.2fs.jpg' % (idx + 1, sec))
            shutil.move(str(src), str(dst))
        return {'dir': str(out_dir), 'frames': len(raw_files), 'fps': fps}
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _resolve_target_video(task, task_dir, state=None):
    from intake import ai_handoff
    for asset in (task.get('assets') or []):
        if asset.get('role') in ('target_video', 'target'):
            local = ai_handoff._asset_local_path(task, asset, task_dir, state)
            if local:
                return local
    return None


def read_cached_analysis(task_dir):
    """快速读取已缓存的 `视频分析/切镜时间.json`，无缓存返回 None。"""
    if not task_dir:
        return None
    cuts_path = Path(task_dir) / '视频分析' / '切镜时间.json'
    if not cuts_path.is_file():
        return None
    try:
        return json.loads(cuts_path.read_text(encoding='utf-8'))
    except Exception:
        return None


def analyze_task_video(task, task_dir, state=None, include_fine_3fps=False, force=False):
    """为单题生成/复用 `视频分析/`（切镜时间.json、全片总览_1fps.jpg、音轨.wav，按需 3fps）。"""
    if not task or not task_dir or not Path(task_dir).is_dir():
        return None
    video_path = _resolve_target_video(task, task_dir, state)
    if not video_path:
        return {'status': 'no_target_video'}

    try:
        st = video_path.stat()
    except OSError:
        return {'status': 'missing_target_video'}

    out_dir = Path(task_dir) / '视频分析'
    cuts_path = out_dir / '切镜时间.json'
    overview_path = out_dir / '全片总览_1fps.jpg'
    audio_path = out_dir / '音轨.wav'
    fine_dir = out_dir / '全片细查_3fps'
    meta_path = out_dir / '.video_analysis_meta.json'
    fingerprint = [video_path.name, st.st_size, st.st_mtime_ns]

    cached = read_cached_analysis(task_dir)
    if not force and cached and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
            if meta.get('fingerprint') == fingerprint and overview_path.is_file():
                if include_fine_3fps and not meta.get('fine_3fps_done'):
                    fine_res = extract_fine_frames_3fps(
                        video_path, fine_dir, duration=cached.get('duration') or 0.0,
                    )
                    if fine_res:
                        cached['fine_3fps'] = fine_res
                        _atomic_write_json(cuts_path, cached)
                        meta['fine_3fps_done'] = True
                        _atomic_write_json(meta_path, meta)
                return cached
        except Exception:
            pass

    if not _find_ffmpeg() or not _find_ffprobe():
        result = {
            'status': 'no_ffmpeg',
            'video': video_path.name,
            'cuts': [],
        }
        _atomic_write_json(cuts_path, result)
        return result

    with _RUN_SEM:
        info = probe_video(video_path)
        if not info:
            result = {
                'status': 'probe_failed',
                'video': video_path.name,
                'cuts': [],
            }
            _atomic_write_json(cuts_path, result)
            return result

        combined = _single_pass_cuts_and_overview(video_path, overview_path, duration=info['duration'])
        if combined is not None:
            cuts, overview = combined
        else:
            cuts = detect_scene_cuts(video_path)
            overview = build_overview_sheet(video_path, overview_path, duration=info['duration'])
        audio_out = extract_audio_wav(video_path, audio_path) if info.get('has_audio') else None
        fine_res = None
        if include_fine_3fps:
            fine_res = extract_fine_frames_3fps(video_path, fine_dir, duration=info['duration'])

        result = {
            'status': 'ready',
            'video': video_path.name,
            'duration': info['duration'],
            'fps': info['fps'],
            'width': info['width'],
            'height': info['height'],
            'codec': info['codec'],
            'has_audio': info['has_audio'],
            'cuts': cuts,
            'overview_sheet': '视频分析/全片总览_1fps.jpg' if overview else None,
            'overview_frames': (overview or {}).get('frames', 0),
            'overview_step_sec': (overview or {}).get('step_sec', 1.0),
            'audio_wav': '视频分析/音轨.wav' if audio_out else None,
            'fine_3fps': fine_res,
        }
        _atomic_write_json(cuts_path, result)
        _atomic_write_json(meta_path, {
            'fingerprint': fingerprint,
            'fine_3fps_done': bool(fine_res),
        })
        return result


def refresh_video_analysis_async(task, batch_dir, state=None, include_fine_3fps=False, on_done=None):
    """后台异步预处理目标视频（带同目录去重），绝不阻塞切题与播放。"""
    from intake import ai_handoff
    task_dir = ai_handoff._resolve_task_dir(task, batch_dir, state)
    if not task_dir:
        return False
    key = (str(task_dir), bool(include_fine_3fps))
    with _LOCK:
        if key in _IN_FLIGHT:
            return False
        _IN_FLIGHT.add(key)

    def _worker():
        try:
            res = analyze_task_video(task, task_dir, state=state, include_fine_3fps=include_fine_3fps)
            if callable(on_done):
                try:
                    on_done(res)
                except Exception:
                    pass
        except Exception:
            pass
        finally:
            with _LOCK:
                _IN_FLIGHT.discard(key)

    threading.Thread(target=_worker, name='pearcy-video-analysis', daemon=True).start()
    return True
