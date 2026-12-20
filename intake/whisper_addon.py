"""可选离线语音转写扩展包（Whisper Add-on）管理与按需转写。

设计原则：
- 主客户端不内置几百 MB 语音模型；用户按需从 GitHub Releases 下载独立扩展包
  (`PearCy-Whisper-*.zip`)，在软件里一键导入后自动安装到持久化目录
  `<data_dir>/addons/whisper/`，以后 PearCy 升级永久复用；
- 仅在用户点击「离线转写台词」时按需在后台运行，绝不在切题时偷偷占用 CPU；
- 转写结果原子落盘至 `<task_dir>/视频分析/音轨转写.txt` 并自动同步进 `发给AI.txt`。
"""
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import zipfile

import client_paths

RELEASE_URL = 'https://github.com/ruyi-creates/PearCy-Workbench/releases/tag/whisper-pack-v1'
_SEM = threading.Semaphore(1)
_LOCK = threading.Lock()
_IN_FLIGHT = set()
_BINARY_NAMES = ('whisper-cli.exe', 'whisper-cli', 'whisper.exe', 'main.exe', 'main')


def addon_dir():
    return client_paths.data_dir() / 'addons' / 'whisper'


def _find_in_dir(root):
    root = Path(root)
    if not root.is_dir():
        return None, None
    binary = None
    model = None
    for p in sorted(root.rglob('*')):
        if not p.is_file():
            continue
        low = p.name.lower()
        if binary is None and low in _BINARY_NAMES:
            binary = p
        if model is None and low.endswith('.bin') and p.stat().st_size > 1024 * 1024:
            model = p
    return binary, model


def find_whisper():
    """探测已安装的 Whisper 扩展包或系统 whisper-cli。"""
    adir = addon_dir()
    binary, model = _find_in_dir(adir)
    if binary and model:
        return {
            'installed': True,
            'engine': 'whisper-cli',
            'binary': str(binary),
            'model': str(model),
            'model_name': model.name,
            'addon_dir': str(adir),
            'download_url': RELEASE_URL,
        }
    sys_cli = shutil.which('whisper-cli') or shutil.which('whisper')
    if sys_cli and model:
        return {
            'installed': True,
            'engine': 'whisper-cli',
            'binary': sys_cli,
            'model': str(model),
            'model_name': model.name,
            'addon_dir': str(adir),
            'download_url': RELEASE_URL,
        }
    return {
        'installed': False,
        'engine': None,
        'binary': str(binary) if binary else None,
        'model': str(model) if model else None,
        'model_name': model.name if model else '',
        'addon_dir': str(adir),
        'download_url': RELEASE_URL,
    }


def install_addon_zip(zip_path):
    """安全校验并解压用户下载的 Whisper 扩展包 (.zip) 到持久化 addons/whisper/。"""
    zpath = Path(zip_path)
    if not zpath.is_file() or zpath.suffix.lower() != '.zip':
        raise ValueError('请选择有效的 .zip 扩展包文件')
    if not zipfile.is_zipfile(zpath):
        raise ValueError('该文件不是有效的 zip 压缩包')

    tmp_dir = Path(tempfile.mkdtemp(prefix='pearcy_whisper_install_'))
    try:
        with zipfile.ZipFile(zpath, 'r') as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                rel = Path(member.filename)
                if rel.is_absolute() or '..' in rel.parts:
                    raise ValueError('扩展包内含非法路径，已拒绝安装')
                target = (tmp_dir / rel).resolve()
                if tmp_dir.resolve() not in target.parents:
                    raise ValueError('扩展包路径越界，已拒绝安装')
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, 'r') as src, open(target, 'wb') as dst:
                    shutil.copyfileobj(src, dst)

        binary, model = _find_in_dir(tmp_dir)
        if not binary and not model:
            raise ValueError('压缩包内未找到 whisper-cli 可执行文件或 .bin 模型文件')

        dest = addon_dir()
        dest.mkdir(parents=True, exist_ok=True)
        for item in tmp_dir.rglob('*'):
            if not item.is_file():
                continue
            rel = item.relative_to(tmp_dir)
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, out)
            if os.name != 'nt' and (out.name.lower() in _BINARY_NAMES or out.suffix in ('.dylib', '.so')):
                try:
                    out.chmod(out.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                except OSError:
                    pass
        status = find_whisper()
        if not status['installed']:
            raise ValueError('扩展包缺少 whisper-cli 或 .bin 模型文件，请确认下载了完整包')
        return status
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def transcribe_wav(wav_path, out_txt_path, timeout=180):
    """调用本地 whisper-cli 对 16kHz WAV 音轨进行离线带时间戳转写。"""
    info = find_whisper()
    if not info['installed']:
        return {'status': 'not_installed', 'download_url': RELEASE_URL}
    wav_path = Path(wav_path)
    if not wav_path.is_file():
        return {'status': 'no_audio'}

    cmd = [
        info['binary'],
        '-m', info['model'],
        '-f', str(wav_path),
        '-l', 'auto',
        '--no-prints',
    ]
    kwargs = {
        'stdout': subprocess.PIPE,
        'stderr': subprocess.PIPE,
        'timeout': timeout,
        'check': False,
        'cwd': str(Path(info['binary']).parent),
    }
    if os.name == 'nt':
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

    with _SEM:
        try:
            proc = subprocess.run(cmd, **kwargs)
        except Exception as exc:
            return {'status': 'failed', 'error': str(exc)}

    stdout = (proc.stdout or b'').decode('utf-8', errors='replace').strip()
    stderr = (proc.stderr or b'').decode('utf-8', errors='replace')
    if proc.returncode != 0 and not stdout:
        return {'status': 'failed', 'error': (stderr or 'whisper-cli exited non-zero')[:240]}

    lang_match = re.search(r'auto-detected language:\s*([a-zA-Z_-]+)', stderr)
    detected_lang = lang_match.group(1) if lang_match else 'auto'

    lines = [
        '# 离线台词转写（由本机 Whisper 扩展包生成，0 Token）',
        f'- 检测语种：{detected_lang}',
        f'- 模型：{info.get("model_name") or ""}',
        '',
        stdout or '（未识别到清晰人声台词）',
    ]
    out_txt_path = Path(out_txt_path)
    out_txt_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_txt_path.with_suffix('.txt.tmp')
    tmp.write_text('\n'.join(lines).rstrip() + '\n', encoding='utf-8')
    os.replace(tmp, out_txt_path)
    return {
        'status': 'ready',
        'path': str(out_txt_path),
        'language': detected_lang,
        'chars': len(stdout),
    }


def transcribe_task_async(task, batch_dir, state=None, on_done=None):
    """后台异步转写当前题的 `视频分析/音轨.wav` → `视频分析/音轨转写.txt`。"""
    from intake import ai_handoff, video_analysis
    info = find_whisper()
    if not info['installed']:
        return {'ok': False, 'installed': False, 'download_url': RELEASE_URL, 'message': '尚未安装离线语音扩展包'}

    task_dir = ai_handoff._resolve_task_dir(task, batch_dir, state)
    if not task_dir:
        return {'ok': False, 'installed': True, 'message': '当前题没有本地素材目录'}

    key = str(task_dir)
    with _LOCK:
        if key in _IN_FLIGHT:
            return {'ok': True, 'installed': True, 'message': '当前题正在离线转写台词，请稍候…'}
        _IN_FLIGHT.add(key)

    def _worker():
        try:
            wav = task_dir / '视频分析' / '音轨.wav'
            if not wav.is_file():
                video_analysis.analyze_task_video(task, task_dir, state=state)
            res = transcribe_wav(wav, task_dir / '视频分析' / '音轨转写.txt')
            if res.get('status') == 'ready':
                ai_handoff.write_ai_handoff(task, batch_dir, state)
            if callable(on_done):
                on_done(res)
        except Exception:
            pass
        finally:
            with _LOCK:
                _IN_FLIGHT.discard(key)

    threading.Thread(target=_worker, name='pearcy-whisper', daemon=True).start()
    return {'ok': True, 'installed': True, 'message': '已在后台开始离线转写台词（0 Token），完成后自动写入 视频分析/音轨转写.txt 与 发给AI.txt'}
