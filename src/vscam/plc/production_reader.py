from __future__ import annotations

"""Leitura da DB de produção via Snap7."""

from typing import Any

import snap7
from snap7.util import get_int

from vscam.config import PlcConnCfg, ProductionDbLayout


class ProductionReader:
    """Leitor de snapshot da produção."""

    def __init__(
        self,
        plc: PlcConnCfg,
        layout: ProductionDbLayout,
    ) -> None:
        self.plc = plc
        self.layout = layout
        self.client = snap7.client.Client()

    def connect(self) -> None:
        if not self.client.get_connected():
            self.client.connect(self.plc.ip, self.plc.rack, self.plc.slot)

    def disconnect(self) -> None:
        try:
            if self.client.get_connected():
                self.client.disconnect()
        except Exception:
            pass

    def _read_raw_block(self) -> bytearray:
        self.connect()
        return bytearray(
            self.client.db_read(
                self.layout.db_number,
                self.layout.db_start,
                self.layout.read_size,
            )
        )

    def _parse_hourly(self, raw: bytearray) -> list[int]:
        hourly: list[int] = []
        for index in range(self.layout.hourly_count):
            offset = self.layout.hourly_start + (index * 2)
            hourly.append(get_int(raw, offset))
        return hourly

    def _parse_totals(self, raw: bytearray) -> dict[str, int]:
        return {
            "t1": get_int(raw, self.layout.total_t1_ofs),
            "t2": get_int(raw, self.layout.total_t2_ofs),
            "t3": get_int(raw, self.layout.total_t3_ofs),
        }

    def read_snapshot(self) -> dict[str, Any]:
        raw = self._read_raw_block()
        return {
            "hourly": self._parse_hourly(raw),
            "totals": self._parse_totals(raw),
        }

    def safe_read_snapshot(self) -> dict[str, Any]:
        try:
            return {
                "ok": True,
                "data": self.read_snapshot(),
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "data": None,
                "error": str(exc),
            }
