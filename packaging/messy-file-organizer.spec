# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for Messy File Organizer (Windows and Linux)."""
import os

from PyInstaller.utils.hooks import collect_submodules

project_root = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [
    (os.path.join(project_root, name), ".")
    for name in ("style_light.qss", "style_dark.qss", "Sen.ttf", "mfo.ico", "mfo.png")
]

# Plyer loads its platform backend dynamically, so it has to be named here.
if os.name == "nt":
    hiddenimports = collect_submodules("plyer.platforms.win")
else:
    hiddenimports = collect_submodules("plyer.platforms.linux")

a = Analysis(
    [os.path.join(project_root, "messy_organizer.py")],
    pathex=[project_root],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="MessyFileOrganizer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(project_root, "mfo.ico"),
)
