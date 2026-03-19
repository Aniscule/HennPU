from __future__ import annotations

"""Leitura da DB de produção via Snap7."""

from typing import Any

import snap7
from snap7.util import get_int

from vscam.config import PlcConnCfg, ProductionDbLayout
from vscam.plc.snap7_client import PlcConn, read_db_bytes, read_db_bytes_from_client


class ProductionReader:
    """Leitor de snapshot da produção.

    O leitor suporta dois modos:
    - conexão temporária, para uso manual/fallback de UI;
    - client compartilhado já conectado, para uso em listeners.
    """

    def __init__(
        self,
        plc: PlcConnCfg,
        layout: ProductionDbLayout,
    ) -> None:
        self.plc = plc
        self.layout = layout
        self.conn = PlcConn(ip=self.plc.ip, rack=self.plc.rack, slot=self.plc.slot)

    def _read_raw_block_from_client(self, client: snap7.client.Client) -> bytearray:
        return bytearray(
            read_db_bytes_from_client(
                client,
                db=self.layout.db_number,
                start=self.layout.db_start,
                size=self.layout.read_size,
            )
        )

    def _read_raw_block_once(self) -> bytearray:
        return bytearray(
            read_db_bytes(
                self.conn,
                db=self.layout.db_number,
                start=self.layout.db_start,
                size=self.layout.read_size,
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

    def _build_snapshot(self, raw: bytearray) -> dict[str, Any]:
        return {
            "hourly": self._parse_hourly(raw),
            "totals": self._parse_totals(raw),
        }

    def read_snapshot(self, client: snap7.client.Client | None = None) -> dict[str, Any]:
        """Lê um snapshot da produção.

        Args:
            client: Client Snap7 já conectado. Quando informado, reutiliza a
                mesma sessão do listener. Quando omitido, abre conexão curta.

        Returns:
            Estrutura com produção horária e totais.
        """

        raw = (
            self._read_raw_block_from_client(client)
            if client is not None
            else self._read_raw_block_once()
        )
        return self._build_snapshot(raw)

    def safe_read_snapshot(self, client: snap7.client.Client | None = None) -> dict[str, Any]:
        """Executa leitura protegida da produção.

        Args:
            client: Client Snap7 já conectado. Use nos listeners para evitar
                abrir uma segunda sessão com o PLC.

        Returns:
            Dicionário com chaves ``ok``, ``data`` e ``error``.
        """

        try:
            return {
                "ok": True,
                "data": self.read_snapshot(client=client),
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "data": None,
                "error": str(exc),
            }
