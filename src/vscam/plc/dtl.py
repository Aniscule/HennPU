from __future__ import annotations
from datetime import datetime
import struct
from typing import Optional

def be_u16(buf: bytes, off: int) -> int:
    return struct.unpack_from(">H", buf, off)[0]

def dtl_no_seconds(buf: bytes, off: int) -> Optional[datetime]:
    year = be_u16(buf, off + 0)
    month = buf[off + 2]
    day = buf[off + 3]
    hour = buf[off + 5]
    minute = buf[off + 6]

    if not (1990 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31 and 0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return datetime(year, month, day, hour, minute, 0, 0)
