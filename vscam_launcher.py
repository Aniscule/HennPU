"""
VSCam onefile launcher.

- Creates writable folders (data/, reports/) next to the exe.
- Copies bundled config/ and assets/ next to the exe on first run (so you can edit).
- Starts Streamlit running the bundled app/app_streamlit.py.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundle_dir() -> Path:
    if _is_frozen():
        return Path(getattr(sys, "_MEIPASS", app_dir())).resolve()
    return app_dir()


def ensure_folder(name: str) -> Path:
    p = app_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def copy_tree_once(rel: str) -> None:
    src = bundle_dir() / rel
    dst = app_dir() / rel
    if src.exists() and not dst.exists():
        shutil.copytree(src, dst)


def copy_file_once(src: Path, dst: Path) -> None:
    if src.exists() and not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def add_dll_paths() -> None:
    if hasattr(os, "add_dll_directory"):
        for p in (bundle_dir(), app_dir()):
            try:
                os.add_dll_directory(str(p))
            except Exception:
                pass


def run_streamlit(script_path: Path) -> None:
    os.chdir(app_dir())
    from streamlit.web import cli as stcli  # type: ignore

    sys.argv = [
        "streamlit",
        "run",
        str(script_path),
        "--server.address=0.0.0.0",
        "--server.port=8501",
    ]
    stcli.main()


def main() -> None:
    add_dll_paths()

    ensure_folder("data")
    ensure_folder("reports")

    copy_tree_once("config")
    copy_tree_once("assets")

    bundled_app = bundle_dir() / "app" / "app_streamlit.py"
    local_app = app_dir() / "app_streamlit.py"
    copy_file_once(bundled_app, local_app)

    script = local_app if local_app.exists() else bundled_app
    if not script.exists():
        raise FileNotFoundError(f"Streamlit app script not found: {script}")

    run_streamlit(script)


if __name__ == "__main__":
    main()
