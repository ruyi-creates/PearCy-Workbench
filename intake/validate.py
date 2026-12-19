"""媒体文件分层校验。

状态分层（不可互相冒充）：
- downloaded  已收到文件：非空、HTTP 实际响应、类型/文件头通过；
- identified  媒体可识别：图片读到尺寸或容器/流信息可解析；
- decoded     完整解码通过：Pillow 完整加载图片，或 ffmpeg 实际解码音视频。

缺少 Pillow / ffmpeg 时不假装通过，明确标注未深检。
"""

import json
import shutil
import struct
import subprocess

from .model import ST_DECODED, ST_DOWNLOADED, ST_FAILED, ST_IDENTIFIED

_IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tif', '.tiff'}
_VIDEO_EXT = {'.mp4', '.mov', '.webm', '.mkv', '.avi', '.flv', '.ts', '.m4v'}
_AUDIO_EXT = {'.mp3', '.wav', '.flac', '.aac', '.ogg', '.m4a', '.wma'}
_MEDIA_CONTENT_TYPES = ('image/', 'video/', 'audio/', 'application/octet-stream')


def find_ffprobe():
    from .preview import ffprobe_path
    return ffprobe_path()


def find_ffmpeg():
    from .preview import ffmpeg_path
    return ffmpeg_path()


def _sniff(path):
    """读取文件头，返回 (kind, detail)。kind: image/video/audio/unknown/bad"""
    try:
        with open(path, 'rb') as fh:
            head = fh.read(64)
    except OSError as exc:
        return 'bad', '无法读取文件：%s' % exc
    if len(head) < 12:
        return 'bad', '文件过小，不是有效媒体'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        w, h = struct.unpack('>II', head[16:24]) if len(head) >= 24 else (0, 0)
        return 'image', {'format': 'png', 'width': w, 'height': h}
    if head.startswith(b'\xff\xd8'):
        return 'image', {'format': 'jpeg', **_jpeg_size(path)}
    if head[:6] in (b'GIF87a', b'GIF89a'):
        w, h = struct.unpack('<HH', head[6:10])
        return 'image', {'format': 'gif', 'width': w, 'height': h}
    if head.startswith(b'BM'):
        w, h = struct.unpack('<ii', head[18:26])
        return 'image', {'format': 'bmp', 'width': w, 'height': h}
    if head.startswith(b'RIFF') and head[8:12] == b'WEBP':
        return 'image', {'format': 'webp', **_webp_size(path)}
    if head[4:8] == b'ftyp':
        brand = head[8:12].decode('latin1', 'replace')
        return 'video', {'format': brand or 'mp4/mov'}
    if head.startswith(b'\x1a\x45\xdf\xa3'):
        return 'video', {'format': 'matroska/webm'}
    if head.startswith(b'ID3') or head[:2] == b'\xff\xfb' or head[:2] == b'\xff\xf3':
        return 'audio', {'format': 'mp3'}
    if head.startswith(b'fLaC'):
        return 'audio', {'format': 'flac'}
    if head.startswith(b'RIFF') and head[8:12] == b'WAVE':
        return 'audio', {'format': 'wav'}
    if head.startswith(b'OggS'):
        return 'audio', {'format': 'ogg'}
    return 'unknown', {'format': None}


def _jpeg_size(path):
    with open(path, 'rb') as fh:
        data = fh.read()
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg_len = struct.unpack('>H', data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack('>HH', data[i + 5:i + 9])
            return {'width': w, 'height': h}
        i += 2 + seg_len
    return {'width': None, 'height': None}


def _webp_size(path):
    with open(path, 'rb') as fh:
        data = fh.read(64)
    if data[12:16] == b'VP8X':
        w = int.from_bytes(data[24:27], 'little') + 1
        h = int.from_bytes(data[27:30], 'little') + 1
        return {'width': w, 'height': h}
    return {'width': None, 'height': None}


def _pil_check(path):
    """Pillow 完整加载；未安装时返回 None。"""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as im:
            im.load()
            return {'format': (im.format or '').lower(), 'width': im.width, 'height': im.height}
    except Exception as exc:  # 损坏或伪装图片
        return {'error': str(exc)}


def _ffprobe_check(path, ffprobe):
    if not ffprobe:
        return None
    cmd = [ffprobe, '-v', 'error', '-print_format', 'json',
           '-show_format', '-show_streams', path]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=120)
        if out.returncode != 0:
            return {'error': out.stderr.decode('utf-8', 'replace')[:400]}
        info = json.loads(out.stdout.decode('utf-8', 'replace'))
        streams = [{'codec_type': s.get('codec_type'),
                    'width': s.get('width'), 'height': s.get('height'),
                    'duration': s.get('duration')} for s in info.get('streams', [])]
        return {'format': info.get('format', {}).get('format_name'),
                'duration': info.get('format', {}).get('duration'), 'streams': streams}
    except Exception as exc:
        return {'error': str(exc)}


def validate_file(path, deep=False):
    """对已下载文件做分层校验，返回 dict(status, detail, notes[])。

    status: downloaded / identified / decoded / failed
    """
    import os
    notes = []
    path = str(path)
    if not os.path.isfile(path):
        return {'status': ST_FAILED, 'detail': '文件不存在', 'notes': ['文件不存在']}
    size = os.path.getsize(path)
    if size == 0:
        return {'status': ST_FAILED, 'detail': '文件大小为0', 'notes': ['空文件']}

    kind, head_detail = _sniff(path)
    if kind == 'bad':
        return {'status': ST_FAILED, 'detail': head_detail, 'notes': [head_detail]}

    detail = dict(head_detail) if isinstance(head_detail, dict) else {'format': head_detail}
    detail['bytes'] = size
    status = ST_DOWNLOADED

    if kind == 'image':
        pil = _pil_check(path)
        if pil is None:
            notes.append('未安装Pillow，仅完成文件头与尺寸读取，未做完整解码校验。')
            status = ST_IDENTIFIED if head_detail.get('width') else ST_DOWNLOADED
        elif 'error' in pil:
            return {'status': ST_FAILED, 'detail': '图片无法完整解码：%s' % pil['error'],
                    'notes': ['Pillow完整加载失败']}
        else:
            detail.update({k: pil[k] for k in ('format', 'width', 'height') if pil.get(k)})
            status = ST_DECODED
            notes.append('Pillow完整加载通过。')
    elif kind == 'video':
        ffprobe = find_ffprobe()
        probe = _ffprobe_check(path, ffprobe) if ffprobe else None
        if probe is None:
            notes.append('未检测到ffprobe，媒体深检未执行（仅文件头与大小检查）。')
            status = ST_DOWNLOADED
        elif 'error' in probe:
            notes.append('ffprobe无法解析：%s' % probe['error'])
            status = ST_DOWNLOADED
        else:
            detail['ffprobe'] = probe
            status = ST_IDENTIFIED
            ffmpeg = find_ffmpeg() if deep else None
            if deep and not ffmpeg:
                notes.append('请求了完整解码深检但未找到ffmpeg，保持“可识别”状态。')
            elif deep:
                rc = subprocess.run(
                    [ffmpeg, '-v', 'error', '-xerror', '-i', path, '-f', 'null', '-'],
                    capture_output=True, timeout=600)
                if rc.returncode == 0:
                    status = ST_DECODED
                    notes.append('ffmpeg完整解码通过。')
                else:
                    notes.append('ffmpeg解码失败：%s'
                                 % rc.stderr.decode('utf-8', 'replace')[:400])
            else:
                notes.append('ffprobe可识别；未做逐帧解码深检（默认不深检，可在设置中开启）。')
    elif kind == 'audio':
        ffprobe = find_ffprobe()
        probe = _ffprobe_check(path, ffprobe) if ffprobe else None
        if probe is None:
            notes.append('未检测到ffprobe，音频深检未执行。')
        elif 'error' in probe:
            notes.append('ffprobe无法解析音频：%s' % probe['error'])
        else:
            detail['ffprobe'] = probe
            status = ST_IDENTIFIED
            ffmpeg = find_ffmpeg() if deep else None
            if deep and not ffmpeg:
                notes.append('请求了完整解码深检但未找到ffmpeg，保持“可识别”状态。')
            elif deep:
                rc = subprocess.run(
                    [ffmpeg, '-v', 'error', '-xerror', '-i', path, '-f', 'null', '-'],
                    capture_output=True, timeout=600)
                if rc.returncode == 0:
                    status = ST_DECODED
                    notes.append('ffmpeg完整解码通过。')
                else:
                    notes.append('ffmpeg解码失败：%s'
                                 % rc.stderr.decode('utf-8', 'replace')[:400])
            else:
                notes.append('ffprobe可识别音频流；未做逐帧解码深检。')
    else:
        notes.append('文件头无法识别为已知媒体类型，请人工打开确认。')
    return {'status': status, 'detail': detail, 'notes': notes}


def content_type_ok(content_type):
    """下载响应的 Content-Type 是否可接受；HTML/登录页一律拒绝。"""
    ct = (content_type or '').split(';')[0].strip().lower()
    if not ct:
        return True, ''
    if ct.startswith('text/html') or ct.startswith('application/xhtml'):
        return False, '响应是HTML（%s），不是媒体文件' % ct
    if ct.startswith(_MEDIA_CONTENT_TYPES):
        return True, ''
    return False, '响应类型异常：%s' % ct
