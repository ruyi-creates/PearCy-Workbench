# -*- mode: python ; coding: utf-8 -*-
import os
from pathlib import Path

source = Path(SPECPATH).resolve()
version = next(line.split("'")[1] for line in (source / 'client_paths.py').read_text().splitlines()
               if line.startswith('VERSION = '))

extra_binaries = []
ffmpeg_dir = os.environ.get('PEARCY_FFMPEG_DIR', '').strip()
if ffmpeg_dir and Path(ffmpeg_dir).is_dir():
    for fname in ('ffmpeg', 'ffprobe'):
        fpath = Path(ffmpeg_dir) / fname
        if fpath.is_file():
            extra_binaries.append((str(fpath), 'bin'))

a = Analysis(
    [str(source / 'desktop.py')],
    pathex=[str(source)],
    binaries=extra_binaries,
    datas=[
        (str(source / 'intake/*.html'), 'intake'),
        (str(source / 'intake/*.js'), 'intake'),
        (str(source / 'intake/*.css'), 'intake'),
        (str(source / 'intake/*.json'), 'intake'),
        (str(source / 'app.icns'), '.'),
        (str(source / 'app-icon.png'), '.'),
    ],
    hiddenimports=[
        'webview.platforms.cocoa', 'PIL.ImageTk',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['webview.platforms.qt', 'webview.platforms.gtk',
              'webview.platforms.cef', 'webview.platforms.winforms'],
    noarchive=False,
    optimize=0,
)
licenses_dir = source / 'third-party-licenses'
if licenses_dir.is_dir():
    a.datas += Tree(str(licenses_dir), prefix='third-party-licenses')

pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='PearCy',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(source / 'app.icns')],
)

coll = COLLECT(
    exe, a.binaries, a.datas, [],
    strip=False,
    upx=False,
    upx_exclude=[],
    name='PearCy',
)

app = BUNDLE(
    coll,
    name='R2V PearCy.app',
    icon=str(source / 'app.icns'),
    bundle_identifier='com.pearcy.workbench',
    info_plist={
        'CFBundleName': 'PearCy',
        'CFBundleDisplayName': f'PearCy 工具台 {version}',
        'CFBundleShortVersionString': version,
        'CFBundleVersion': version,
        'NSHighResolutionCapable': True,
    },
)
