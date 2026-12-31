# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

BASE_DIR = Path(SPECPATH)

_webview_datas = []
_webview_hidden = []
try:
    _webview_datas = collect_data_files('webview')
    _webview_hidden = collect_submodules('webview')
except Exception:
    pass

_backend_hidden = []
try:
    _backend_hidden = collect_submodules('qz_backend')
except Exception:
    pass

a = Analysis(
    [str(BASE_DIR / 'app.py')],
    pathex=[str(BASE_DIR)],
    binaries=[],
    datas=[
        (str(BASE_DIR / 'ui'), 'ui'),
        (str(BASE_DIR / 'core' / 'mihomo.exe'), 'core'),
    ] + _webview_datas,
    hiddenimports=[
        'clr',
        'pythonnet',
        'webview',
        'webview.platforms.edgechromium',
        'qz_backend',
        'qz_backend.state',
        'qz_backend.icons',
        'qz_backend.core_sys',
        'qz_backend.subs_rules',
        'qz_backend.updater',
        'qz_backend.desktop_shell',
    ] + _webview_hidden + _backend_hidden,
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
    name='Qingzhou',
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
    uac_admin=False,
    icon=[str(BASE_DIR / 'ui' / 'qingzhou.ico')],
    version=str(BASE_DIR / 'version_info.txt') if (BASE_DIR / 'version_info.txt').exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Qingzhou',
)
