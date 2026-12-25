# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（带到期时间的版本，名字后缀 26）。

用 build_26.bat 生成 dist\CANViewer26\CANViewer26.exe，
到期时间在 run_trial.py 里改。
"""
import os

block_cipher = None

_rust = os.path.join('canview', '_rust.pyd')
_binaries = [(_rust, 'canview')] if os.path.exists(_rust) else []

a = Analysis(
    ['run_trial.py'],
    pathex=[],
    binaries=_binaries,
    datas=[],
    hiddenimports=['pandas'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'scipy', 'PyQt6', 'PySide2', 'PySide6', 'tkinter'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='CANViewer26',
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
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='CANViewer26',
)
