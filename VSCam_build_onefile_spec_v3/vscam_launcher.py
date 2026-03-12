"""
VSCam onefile launcher.

Responsibilities:
- Ensure writable folders (data/, reports/) exist next to the exe.
- Copy bundled config/ and assets/ next to the exe on first run (so you can edit).
- Start Streamlit running the bundled app/app_streamlit.py.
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
    # Help Windows find snap7.dll in onefile extraction dir or next to exe.
    if hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(str(bundle_dir()))
        except Exception:
            pass
        try:
            os.add_dll_directory(str(app_dir()))
        except Exception:
            pass


def run_streamlit(script_path: Path) -> None:
    # Prefer streamlit.web.cli.main, fallback to older import paths.
    try:
        from streamlit.web import cli as stcli  # type: ignore
    except Exception:
        from streamlit.web import bootstrap as stbootstrap  # type: ignore

        # Fallback to bootstrap (older/newer variants)
        stbootstrap.run(
            str(script_path),
            command_line=None,
            args=[],
            flag_options={},
        )
        return

    # Ensure we run relative to exe folder so config/assets/data resolve nicely.
    os.chdir(app_dir())

    # Build argv for streamlit.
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

    # Make writable dirs beside exe
    ensure_folder("data")
    ensure_folder("reports")

    # Copy editable resources beside exe on first run
    copy_tree_once("config")
    copy_tree_once("assets")

    # Copy the app script beside exe (optional), and run the bundled copy.
    bundled_app = bundle_dir() / "app" / "app_streamlit.py"
    local_app = app_dir() / "app_streamlit.py"
    copy_file_once(bundled_app, local_app)

    # Prefer local copy (so you can edit without rebuilding); fallback to bundled.
    script = local_app if local_app.exists() else bundled_app
    if not script.exists():
        raise FileNotFoundError(f"Streamlit app script not found: {script}")

    run_streamlit(script)


if __name__ == "__main__":
    main()
