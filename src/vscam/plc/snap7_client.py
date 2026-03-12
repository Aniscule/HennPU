from __future__ import annotations
from dataclasses import dataclass
import snap7

@dataclass
class PlcConn:
    ip: str
    rack: int = 0
    slot: int = 1
    port: int = 102

def db_read_chunked(client: snap7.client.Client, db: int, start: int, size: int, chunk: int = 200) -> bytes:
    data = bytearray()
    off = 0
    while off < size:
        n = min(chunk, size - off)
        data += client.db_read(db, start + off, n)
        off += n
    return bytes(data)

def read_db_bytes(conn: PlcConn, db: int, start: int, size: int) -> bytes:
    c = snap7.client.Client()
    c.connect(conn.ip, conn.rack, conn.slot, conn.port)
    try:
        return db_read_chunked(c, db, start, size, chunk=200)
    finally:
        c.disconnect()
