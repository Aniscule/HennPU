from __future__ import annotations

"""Coletor de histórico da câmera via Snap7."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import snap7

from vscam.config import (
    CameraCfg,
    ConfigError,
    PlcConnCfg,
    SystemConfig,
    load_system_config,
    resolve_camera,
)
from vscam.plc.parser import RECORD_SIZE, parse_history
from vscam.plc.snap7_client import PlcConn, read_db_bytes, read_db_bytes_from_client
from vscam.services.sanitizer import sanitize_records
from vscam.storage.json_store import append_jsonl, get_daily_file, load_existing_keys


@dataclass
class CollectResult:
    """Resultado padronizado de uma execução de coleta."""

    ok: bool
    triggered: bool
    message: str
    camera_id: str | None = None
    file_path: str | None = None
    input_total: int = 0
    valid_total: int = 0
    written: int = 0
    duplicates_skipped: int = 0
    discarded_total: int = 0
    stats: dict[str, Any] | None = None


class VSCamCollector:
    """Coletor por disparo para histórico de uma câmera configurada."""

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        camera_id: str | None = None,
        config: SystemConfig | None = None,
        config_path: str | Path | None = None,
        plc: PlcConnCfg | None = None,
        camera: CameraCfg | None = None,
    ) -> None:
        self.config = config or load_system_config(config_path)
        self.camera = camera or resolve_camera(self.config, camera_id)
        self.plc = plc or self.config.plc

        effective_data_dir = Path(data_dir or self.config.runtime.data_dir)
        effective_data_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = effective_data_dir

        self.conn = PlcConn(ip=self.plc.ip, rack=self.plc.rack, slot=self.plc.slot)
        self._last_trigger_state = False

    def _read_from_plc(self, client: snap7.client.Client | None = None) -> bytes:
        """Lê o histórico da câmera do PLC.

        Args:
            client: Client Snap7 compartilhado já conectado. Quando omitido,
                a função usa uma conexão temporária.

        Returns:
            Bytes crus do buffer de histórico da câmera.
        """

        size = self.camera.history.max_records * RECORD_SIZE
        if client is not None:
            return read_db_bytes_from_client(
                client,
                db=self.camera.history.db_number,
                start=self.camera.history.db_start,
                size=size,
            )

        return read_db_bytes(
            self.conn,
            db=self.camera.history.db_number,
            start=self.camera.history.db_start,
            size=size,
        )

    def _parse_and_sanitize(self, raw: bytes) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        parsed = parse_history(raw, max_records=self.camera.history.max_records)
        cleaned, stats = sanitize_records(parsed)
        return cleaned, stats

    def _persist_records(self, records: list[dict[str, Any]]) -> tuple[Path, int, int]:
        daily_file = get_daily_file(
            base_dir=self.data_dir,
            camera_id=self.camera.id,
        )
        existing_keys = load_existing_keys(daily_file)
        written, skipped = append_jsonl(daily_file, records, dedupe_keys=existing_keys)
        return daily_file, written, skipped

    def _build_success_result(
        self,
        daily_file: Path,
        written: int,
        skipped: int,
        stats: dict[str, Any],
    ) -> CollectResult:
        input_total = int(stats.get("input_total", 0))
        kept = int(stats.get("kept", 0))
        discarded_total = max(0, input_total - kept)

        msg = (
            f"Coleta {self.camera.id} concluída | válidos={kept} | gravados={written} | "
            f"duplicados={skipped} | descartados={discarded_total}"
        )

        return CollectResult(
            ok=True,
            triggered=True,
            message=msg,
            camera_id=self.camera.id,
            file_path=str(daily_file),
            input_total=input_total,
            valid_total=kept,
            written=written,
            duplicates_skipped=skipped,
            discarded_total=discarded_total,
            stats=stats,
        )

    def collect_once(self, client: snap7.client.Client | None = None) -> CollectResult:
        """Executa uma coleta única.

        Args:
            client: Client Snap7 compartilhado já conectado. Use este modo nos
                listeners em loop contínuo para evitar múltiplas sessões no PLC.

        Returns:
            Estrutura padronizada com o resultado da coleta.
        """

        try:
            raw = self._read_from_plc(client=client)
            cleaned, stats = self._parse_and_sanitize(raw)
            daily_file, written, skipped = self._persist_records(cleaned)
            return self._build_success_result(
                daily_file=daily_file,
                written=written,
                skipped=skipped,
                stats=stats,
            )
        except (ConfigError, Exception) as exc:
            return CollectResult(
                ok=False,
                triggered=True,
                camera_id=self.camera.id if hasattr(self, "camera") else None,
                message=f"Falha na coleta: {exc}",
            )

    def handle_trigger(self, trigger: bool) -> CollectResult:
        rising_edge = trigger and (not self._last_trigger_state)
        self._last_trigger_state = trigger

        if not rising_edge:
            return CollectResult(
                ok=True,
                triggered=False,
                camera_id=self.camera.id,
                message="Sem borda de subida (nenhuma coleta executada).",
            )

        return self.collect_once()

    def reset_trigger_memory(self) -> None:
        self._last_trigger_state = False
