# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（30 天试用版）。

用 build_trial.bat 生成 dist\CANViewerTrial\CANViewerTrial.exe，
到期时间在 run_trial.py 里写死。
"""

block_cipher = None

a = Analysis(
    ['run_trial.py'],
    pathex=[],
    binaries=[],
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
    name='CANViewerTrial',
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
    name='CANViewerTrial',
)
