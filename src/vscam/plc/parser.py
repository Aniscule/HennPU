from __future__ import annotations
import struct
from typing import List
from .models import PlcRecord
from .dtl import dtl_no_seconds

RECORD_SIZE = 24  # 3*REAL (12) + DTL (12)

def be_f32(buf: bytes, off: int) -> float:
    return struct.unpack_from(">f", buf, off)[0]

def parse_history(raw: bytes, max_records: int = 100) -> List[PlcRecord]:
    n = min(max_records, len(raw) // RECORD_SIZE)
    out: List[PlcRecord] = []
    for i in range(n):
        base = i * RECORD_SIZE
        x = be_f32(raw, base + 0)
        y = be_f32(raw, base + 4)
        ang = be_f32(raw, base + 8)
        ts = dtl_no_seconds(raw, base + 12)
        out.append(PlcRecord(idx=i + 1, ts=ts, x=x, y=y, angulo=ang))
    return out
