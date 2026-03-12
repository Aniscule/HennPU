from __future__ import annotations

# ============================================================
# SANITIZER
# Saneamento de registros lidos do PLC (histórico da câmera)
#
# Responsabilidades:
#   1) Validar timestamp
#   2) Validar X / Y / Ângulo
#   3) Aplicar regras de descarte
#   4) Converter para CleanRecord (pronto para persistência)
#   5) Retornar estatísticas de saneamento
# ============================================================

# ============================================================
# IMPORTS
# ============================================================
from dataclasses import dataclass
from math import isfinite
from typing import Iterable, Any

from vscam.plc.models import PlcRecord


# ============================================================
# MODELO DE SAÍDA (REGISTRO SANEADO)
# ============================================================
@dataclass
class CleanRecord:
    """
    Registro pronto para persistência (JSONL) e dashboard.
    """
    idx: int
    ts: str          # "YYYY-MM-DD HH:MM"
    x: float
    y: float
    angulo: float


# ============================================================
# SANEAMENTO PRINCIPAL
# ============================================================
def sanitize_records(records: Iterable[PlcRecord]) -> tuple[list[CleanRecord], dict[str, Any]]:
    """
    Aplica as regras de saneamento definidas para o histórico da câmera.

    Regras:
      - Timestamp inválido/vazio -> descarta
      - X inválido/vazio -> descarta
      - Y inválido/vazio -> descarta
      - X == 0 -> descarta
      - Y == 0 -> descarta
      - Ângulo inválido/vazio -> descarta
      - Ângulo pode ser 0

    Retorna:
      (cleaned_records, stats)
    """
    cleaned: list[CleanRecord] = []

    stats: dict[str, Any] = {
        "input_total": 0,
        "kept": 0,
        "discard_ts_invalid": 0,
        "discard_x_invalid": 0,
        "discard_y_invalid": 0,
        "discard_angulo_invalid": 0,
        "discard_x_zero": 0,
        "discard_y_zero": 0,
    }

    for r in records:
        stats["input_total"] += 1

        # ----------------------------------------------------
        # Timestamp obrigatório
        # ----------------------------------------------------
        if r.ts is None:
            stats["discard_ts_invalid"] += 1
            continue

        # ----------------------------------------------------
        # X obrigatório + não zero
        # ----------------------------------------------------
        if r.x is None or not isfinite(r.x):
            stats["discard_x_invalid"] += 1
            continue

        if r.x == 0.0:
            stats["discard_x_zero"] += 1
            continue

        # ----------------------------------------------------
        # Y obrigatório + não zero
        # ----------------------------------------------------
        if r.y is None or not isfinite(r.y):
            stats["discard_y_invalid"] += 1
            continue

        if r.y == 0.0:
            stats["discard_y_zero"] += 1
            continue

        # ----------------------------------------------------
        # Ângulo obrigatório (pode ser zero)
        # ----------------------------------------------------
        if r.angulo is None or not isfinite(r.angulo):
            stats["discard_angulo_invalid"] += 1
            continue

        # ----------------------------------------------------
        # Registro válido -> converte e armazena
        # ----------------------------------------------------
        cleaned.append(
            CleanRecord(
                idx=r.idx,
                ts=r.ts.strftime("%Y-%m-%d %H:%M"),
                x=float(r.x),
                y=float(r.y),
                angulo=float(r.angulo),
            )
        )
        stats["kept"] += 1

    return cleaned, stats