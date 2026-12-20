"""面板内媒体预览辅助（不依赖 GUI 控件，便于测试）。

- 图片：PIL 加载 / 缩略图 / 缩放图，按需生成并缓存；
- 视频：用 ffmpeg 抽帧到临时目录，供界面按帧播放/暂停/拖动进度；
- 音频：用 ffmpeg 抽取为 WAV，供系统播放（Windows winsound / macOS afplay）。

ffmpeg 缺失时 prepare_video / prepare_audio 抛 PreviewUnsupported，
界面应回退到「用系统播放器打开」并明确说明原因。
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading

# 安装程序会把 Pillow 放在程序目录下的 pylibs\cp3XX\ 里（免 pip 安装）。
# 这里在导入 PIL 之前把与当前 Python ABI 匹配的那份加入 sys.path。
_LIBROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'pylibs')
_TAG = 'cp%d%d' % (sys.version_info[0], sys.version_info[1])
for _p in (os.path.join(_LIBROOT, _TAG),):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)
        break

from .model import ST_DECODED, ST_IDENTIFIED

try:
    from PIL import Image, ImageTk
except ImportError:  # pragma: no cover
    Image = None
    ImageTk = None


class PreviewUnsupported(Exception):
    """面板内预览不可用（通常因为缺少 ffmpeg）。"""


def _find_media_binary(name):
    exe_name = name + '.exe' if sys.platform == 'win32' else name
    bundled = []
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        bundled.append(os.path.join(meipass, 'bin', exe_name))
        bundled.append(os.path.join(meipass, exe_name))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    bundled.append(os.path.join(exe_dir, 'bin', exe_name))
    bundled.append(os.path.join(exe_dir, exe_name))
    for path in bundled:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    found = shutil.which(name)
    if found:
        return found
    candidates = []
    if sys.platform == 'darwin':
        for d in ('/opt/homebrew/bin', '/usr/local/bin', '/opt/local/bin', os.path.expanduser('~/.local/bin')):
            candidates.append(os.path.join(d, exe_name))
    elif sys.platform == 'win32':
        for d in (
            os.path.expandvars(r'%LOCALAPPDATA%\Microsoft\WinGet\Links'),
            r'C:\ffmpeg\bin',
            r'C:\Program Files\ffmpeg\bin',
        ):
            candidates.append(os.path.join(d, exe_name))
    else:
        for d in ('/usr/local/bin', '/usr/bin', os.path.expanduser('~/.local/bin')):
            candidates.append(os.path.join(d, exe_name))
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def ffmpeg_path():
    return _find_media_binary('ffmpeg')


def ffprobe_path():
    return _find_media_binary('ffprobe')


def _probe(path):
    fp = ffprobe_path()
    if not fp:
        return None
    try:
        out = subprocess.run(
            [fp, '-v', 'error', '-print_format', 'json',
             '-show_format', '-show_streams', path],
            capture_output=True, timeout=60)
        if out.returncode != 0:
            return None
        return __import__('json').loads(out.stdout.decode('utf-8', 'replace'))
    except Exception:
        return None


class ImageCache:
    """图片缓存：缓存 PIL 图像对象（不依赖 Tk，可在无窗口环境测试）。

    界面层用 to_photo() 转成 PhotoImage 并自行持有引用，避免 Tk 回收。
    """

    def __init__(self, max_entries=400):
        self._cache = {}
        self._order = []
        self.max_entries = max_entries
        self._lock = threading.Lock()

    def _sig(self, path, max_px):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return '%s:%d:%d:%d' % (path, st.st_mtime_ns, st.st_size, max_px)

    def get_thumb(self, path, max_px=220):
        """返回等比缩略图（PIL Image）。"""
        if Image is None:
            return None
        sig = self._sig(path, max_px)
        if sig is None:
            return None
        with self._lock:
            if sig in self._cache:
                return self._cache[sig]
        try:
            with Image.open(path) as source:
                source.load()
                source.thumbnail((max_px, max_px), Image.LANCZOS)
                im = source.copy()
        except Exception:
            return None
        with self._lock:
            self._cache[sig] = im
            self._order.append(sig)
            if len(self._order) > self.max_entries:
                old = self._order.pop(0)
                self._cache.pop(old, None)
        return im

    def get_full(self, path, max_px=1200):
        """返回用于查看的较大图（PIL Image，按比例缩放避免超大内存）。"""
        if Image is None:
            return None
        try:
            with Image.open(path) as source:
                source.load()
                w, h = source.size
                scale = min(1.0, max_px / max(w, h))
                if scale < 1.0:
                    return source.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
                return source.copy()
        except Exception:
            return None


def to_photo(pil_image, master=None):
    """PIL 图像 → Tk PhotoImage（需要已存在的 Tk root）。"""
    if pil_image is None or ImageTk is None:
        return None
    try:
        return ImageTk.PhotoImage(pil_image, master=master)
    except Exception:
        return None


class VideoFrames:
    """用 ffmpeg 把视频抽成预览帧序列。"""

    def __init__(self, path, fps=5, workdir=None):
        if not ffmpeg_path():
            raise PreviewUnsupported('未检测到 ffmpeg，无法在面板内播放视频；'
                                     '请使用「用系统播放器打开」。')
        self.path = path
        self.fps = fps
        self.workdir = workdir or tempfile.mkdtemp(prefix='r2v_vid_')
        self.frame_dir = os.path.join(self.workdir, 'frames')
        os.makedirs(self.frame_dir, exist_ok=True)
        info = _probe(path)
        self.duration = float(info['format']['duration']) if info and info.get('format', {}).get('duration') else 0.0
        streams = [s for s in (info.get('streams', []) if info else [])
                   if s.get('codec_type') == 'video']
        v = streams[0] if streams else {}
        self.width = int(v.get('width') or 0)
        self.height = int(v.get('height') or 0)
        self.frame_files = []
        try:
            self._extract()
        except Exception:
            self.cleanup()
            raise

    def _extract(self):
        # 限制最多 240 帧，避免超长视频抽太多
        fps = self.fps
        if self.duration and self.duration > 0:
            max_frames = 240
            if self.duration * fps > max_frames:
                fps = max(0.001, max_frames / self.duration)
        pattern = os.path.join(self.frame_dir, 'f%05d.jpg')
        cmd = [ffmpeg_path(), '-y', '-loglevel', 'error', '-i', self.path,
               '-vf', "fps=%.3f,scale='min(1280,iw)':-2" % fps,
               '-frames:v', '240', '-q:v', '4', pattern]
        rc = subprocess.run(cmd, capture_output=True, timeout=300)
        if rc.returncode != 0:
            raise PreviewUnsupported('ffmpeg 抽帧失败：%s'
                                     % rc.stderr.decode('utf-8', 'replace')[:200])
        files = sorted(
            os.path.join(self.frame_dir, f) for f in os.listdir(self.frame_dir)
            if f.endswith('.jpg'))
        if not files:
            raise PreviewUnsupported('未抽到任何视频帧，文件可能已损坏或格式不支持。')
        self.frame_files = files
        self.fps = fps

    def frame_index_for_time(self, t):
        return max(0, min(len(self.frame_files) - 1, int(round(t * self.fps))))

    def frame_path(self, idx):
        if 0 <= idx < len(self.frame_files):
            return self.frame_files[idx]
        return None

    def cleanup(self):
        try:
            shutil.rmtree(self.workdir, ignore_errors=True)
        except Exception:
            pass


class AudioClip:
    """音频：抽成 WAV 后用系统播放器播放（支持播放/停止）。"""

    def __init__(self, path, workdir=None):
        if not ffmpeg_path():
            raise PreviewUnsupported('未检测到 ffmpeg，无法在面板内播放音频；'
                                     '请使用「用系统播放器打开」。')
        self.path = path
        self.workdir = workdir or tempfile.mkdtemp(prefix='r2v_aud_')
        self.wav = os.path.join(self.workdir, 'clip.wav')
        info = _probe(path)
        self.duration = float(info['format']['duration']) if info and info.get('format', {}).get('duration') else 0.0
        cmd = [ffmpeg_path(), '-y', '-loglevel', 'error', '-i', path,
               '-ar', '44100', '-ac', '1', self.wav]
        rc = subprocess.run(cmd, capture_output=True, timeout=300)
        if rc.returncode != 0 or not os.path.isfile(self.wav):
            raise PreviewUnsupported('ffmpeg 抽取音频失败：%s'
                                     % rc.stderr.decode('utf-8', 'replace')[:200])

    def play(self):
        return _play_wav(self.wav)

    def stop(self):
        _stop_wav()

    def cleanup(self):
        try:
            shutil.rmtree(self.workdir, ignore_errors=True)
        except Exception:
            pass


# --------------------------------------------------------------------------
# 系统音频播放（跨平台，最简单可用）
# --------------------------------------------------------------------------
_audio_lock = threading.Lock()
_audio_proc = None


def _play_wav(wav_path):
    import sys
    with _audio_lock:
        _stop_wav()
        global _audio_proc
        if sys.platform.startswith('win'):
            try:
                import winsound
                winsound.PlaySound(wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
                return True
            except Exception:
                return False
        elif sys.platform == 'darwin':
            _audio_proc = subprocess.Popen(['afplay', wav_path])
            return True
        else:
            _audio_proc = subprocess.Popen(['aplay', wav_path])
            return True


def _stop_wav():
    global _audio_proc
    import sys
    if sys.platform.startswith('win'):
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass
    elif _audio_proc is not None:
        try:
            _audio_proc.terminate()
        except Exception:
            pass
        _audio_proc = None


def file_sha_short(path):
    h = hashlib.sha1()
    try:
        with open(path, 'rb') as fh:
            for chunk in iter(lambda: fh.read(65536), b''):
                h.update(chunk)
    except OSError:
        return 'unknown'
    return h.hexdigest()[:10]
