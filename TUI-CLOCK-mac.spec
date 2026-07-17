# -*- mode: python ; coding: utf-8 -*-
# macOS build spec for TUI-CLOCK -> produces dist/TUI-CLOCK.app
import os

# Directory containing this spec file (PyInstaller injects SPECPATH).
PROJ = SPECPATH

a = Analysis(
    [os.path.join(PROJ, 'tui_clock.py')],
    pathex=[PROJ],
    binaries=[],
    datas=[
        (os.path.join(PROJ, 'assets/fonts'), 'assets/fonts'),
        (os.path.join(PROJ, 'tick.mp3'), '.'),
        (os.path.join(PROJ, 'siren.mp3'), '.'),
    ],
    hiddenimports=['PyQt6.QtMultimedia'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='TUI-CLOCK',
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
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='TUI-CLOCK',
)

app = BUNDLE(
    coll,
    name='TUI-CLOCK.app',
    icon=None,
    bundle_identifier='app.taymio.tuiclock',
    info_plist={
        'CFBundleName': 'TUI-CLOCK',
        'CFBundleDisplayName': 'TUI-CLOCK',
        'CFBundleShortVersionString': '1.0.0',
        'CFBundleVersion': '1.0.0',
        'NSHighResolutionCapable': True,
        # Overlay widget: run as a menu-bar accessory (no Dock icon).
        'LSUIElement': True,
    },
)
