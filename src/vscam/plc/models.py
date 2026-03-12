from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, List

@dataclass
class PlcRecord:
    idx: int
    ts: Optional[datetime]   # timestamp sem segundos
    x: float
    y: float
    angulo: float
