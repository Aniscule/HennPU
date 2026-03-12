# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec (onefile) for VSCam Streamlit dashboard.

Run from project root:
  pyinstaller --noconfirm --clean VSCam_onefile.spec
"""

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.building.datastruct import Tree

# IMPORTANT: In some PyInstaller versions, __file__ is not injected into spec namespace.
# We therefore anchor paths to the current working directory (run PyInstaller from project root).
project_root = Path(os.getcwd()).resolve()

# Basic sanity check: if user ran PyInstaller from elsewhere, try to recover.
if not (project_root / "pyproject.toml").exists():
    # best-effort fallback to directory of the invoked spec file (argv[0])
    try:
        maybe = Path(sys.argv[0]).resolve().parent
        if (maybe / "pyproject.toml").exists():
            project_root = maybe
    except Exception:
        pass

src_path = project_root / "src"
pathex = [str(src_path)] if src_path.exists() else []

# Data files (copied out by launcher on first run)
datas = []
if (project_root / "config").exists():
    datas += [Tree(str(project_root / "config"), prefix="config")]
if (project_root / "assets").exists():
    datas += [Tree(str(project_root / "assets"), prefix="assets")]

# Include the Streamlit entry script as a data file so streamlit can "run <file>"
app_script = project_root / "src" / "vscam" / "ui" / "app_streamlit.py"
if app_script.exists():
    datas += [(str(app_script), "app")]

# Streamlit ships front-end assets; include its package data files.
try:
    datas += collect_data_files("streamlit")
except Exception:
    pass

# Optional: include Altair/Vega datasets if present (safe if missing).
for pkg in ("altair", "vega_datasets"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

# Hidden imports
hiddenimports = []
for pkg in ("vscam", "snap7", "streamlit", "altair", "pandas", "matplotlib"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass

# Binaries (snap7.dll)
binaries = []

# Prefer a project-root snap7.dll if user provided one.
root_dll = project_root / "snap7.dll"
if root_dll.exists():
    binaries += [(str(root_dll), ".")]

# Otherwise try to find snap7.dll from python-snap7 package.
try:
    import snap7  # noqa: F401
    snap7_dir = Path(snap7.__file__).resolve().parent
    dll = snap7_dir / "lib" / "snap7.dll"
    if dll.exists():
        binaries += [(str(dll), ".")]
except Exception:
    pass

block_cipher = None

a = Analysis(
    ["vscam_launcher.py"],
    pathex=pathex,
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="VSCam",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,  # set False if you want no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    onefile=True,
)
