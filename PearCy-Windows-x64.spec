# -*- mode: python ; coding: utf-8 -*-
import os
from pathlib import Path

source = Path(SPECPATH).resolve()
exe_name = os.environ.get('PEARCY_EXE_NAME', 'PearCy-v4.9.1-Windows-x64')


a = Analysis(
    [str(source / 'desktop.py')],
    pathex=[str(source)],
    binaries=[],
    datas=[(str(source / 'intake/*.html'), 'intake'), (str(source / 'intake/*.js'), 'intake'), (str(source / 'intake/*.css'), 'intake'), (str(source / 'intake/*.json'), 'intake'), (str(source / 'app.ico'), '.')],
    hiddenimports=['webview.platforms.winforms', 'webview.platforms.edgechromium', 'PIL.ImageTk'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['webview.platforms.qt', 'webview.platforms.gtk', 'webview.platforms.cef'],
    noarchive=False,
    optimize=0,
)
licenses_dir = source / 'third-party-licenses'
if licenses_dir.is_dir():
    a.datas += Tree(str(licenses_dir), prefix='third-party-licenses')
a.datas += [('app-icon.png', str(source / 'app-icon.png'), 'DATA')]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=exe_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(source / 'app.ico')],
)


