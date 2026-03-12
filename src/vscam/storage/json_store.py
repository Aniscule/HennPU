from __future__ import annotations

# ============================================================
# JSON STORE
# Persistência em JSONL para histórico da câmera
# ============================================================

import json
from datetime import date
from pathlib import Path
from typing import Any, Iterable

import shutil

from vscam.services.sanitizer import CleanRecord


def _camera_root(base_dir: str | Path, camera_id: str | None = None) -> Path:
    root = Path(base_dir)
    root.mkdir(parents=True, exist_ok=True)
    if camera_id:
        root = root / camera_id
        root.mkdir(parents=True, exist_ok=True)
    return root


def get_daily_file(
    base_dir: str | Path = "data",
    day: date | None = None,
    camera_id: str | None = None,
) -> Path:
    """Retorna o arquivo JSONL diário.

    Quando ``camera_id`` é informado, os arquivos passam a ser segregados por
    câmera, por exemplo: ``data/CamLX01/2026-03-12.jsonl``.
    """

    current_day = day or date.today()
    root = _camera_root(base_dir=base_dir, camera_id=camera_id)
    return root / f"{current_day.isoformat()}.jsonl"


def resolve_daily_file_for_read(
    base_dir: str | Path = "data",
    day: date | None = None,
    camera_id: str | None = None,
) -> Path:
    """Resolve o arquivo diário para leitura com fallback legado.

    Ordem:
    1. arquivo segregado por câmera;
    2. arquivo legado plano em ``data/YYYY-MM-DD.jsonl``.
    """

    preferred = get_daily_file(base_dir=base_dir, day=day, camera_id=camera_id)
    if preferred.exists() or not camera_id:
        return preferred
    return get_daily_file(base_dir=base_dir, day=day, camera_id=None)


def record_to_obj(r: CleanRecord) -> dict[str, Any]:
    return {
        "ts": r.ts,
        "idx": r.idx,
        "x": r.x,
        "y": r.y,
        "angulo": r.angulo,
    }


def make_key_from_obj(obj: dict[str, Any]) -> tuple:
    return (
        str(obj.get("ts", "")),
        round(float(obj.get("x", 0.0)), 6),
        round(float(obj.get("y", 0.0)), 6),
        round(float(obj.get("angulo", 0.0)), 6),
    )


def load_existing_keys(file_path: str | Path) -> set[tuple]:
    path = Path(file_path)
    keys: set[tuple] = set()

    if not path.exists():
        return keys

    with path.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                keys.add(make_key_from_obj(obj))
            except Exception:
                continue

    return keys


def append_jsonl(
    file_path: str | Path,
    rows: Iterable[CleanRecord],
    dedupe_keys: set[tuple] | None = None,
) -> tuple[int, int]:
    path = Path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    local_keys = dedupe_keys if dedupe_keys is not None else set()
    written = 0
    skipped = 0

    with path.open("a", encoding="utf-8") as file:
        for row in rows:
            obj = record_to_obj(row)
            key = make_key_from_obj(obj)

            if key in local_keys:
                skipped += 1
                continue

            file.write(json.dumps(obj, ensure_ascii=False) + "\n")
            local_keys.add(key)
            written += 1

    return written, skipped


def read_jsonl(file_path: str | Path) -> list[dict[str, Any]]:
    path = Path(file_path)
    if not path.exists():
        return []

    rows: list[dict[str, Any]] = []

    with path.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue

    return rows


def clear_daily_history(
    base_dir: str | Path = "data",
    day: date | None = None,
    camera_id: str | None = None,
) -> tuple[bool, str]:
    """Remove o arquivo JSONL diário da câmera informada.

    Returns:
        Tupla ``(ok, mensagem)`` com o resultado da operação.
    """

    target = get_daily_file(base_dir=base_dir, day=day, camera_id=camera_id)
    legacy = get_daily_file(base_dir=base_dir, day=day, camera_id=None)

    if target.exists():
        target.unlink()
        return True, f"Histórico removido: {target}"

    if camera_id and legacy.exists():
        legacy.unlink()
        return True, f"Histórico legado removido: {legacy}"

    return False, "Nenhum histórico do dia foi encontrado para remoção."


def clear_camera_history(
    base_dir: str | Path = "data",
    camera_id: str | None = None,
) -> tuple[int, str]:
    """Remove toda a pasta de histórico de uma câmera.

    Quando ``camera_id`` não for informado, remove apenas arquivos JSONL
    diretamente na raiz do diretório base.
    """

    root = _camera_root(base_dir=base_dir, camera_id=camera_id) if camera_id else Path(base_dir)
    if not root.exists():
        return 0, "Nenhum histórico encontrado para remoção."

    removed = 0
    if camera_id:
        for item in root.rglob("*.jsonl"):
            item.unlink()
            removed += 1
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
    else:
        for item in root.glob("*.jsonl"):
            item.unlink()
            removed += 1

    if removed == 0:
        return 0, "Nenhum arquivo de histórico foi removido."
    return removed, f"{removed} arquivo(s) de histórico removido(s)."
