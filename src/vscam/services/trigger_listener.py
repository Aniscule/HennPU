from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import snap7
from snap7.util import get_dint, set_dint

from vscam.config import HandshakeLayout, PlcConnCfg, SystemConfig, load_system_config, resolve_camera
from vscam.plc.snap7_client import PlcConn, disconnect_plc, ensure_connected
from vscam.services.collector import VSCamCollector


class TriggerListener:
    """Serviço PLC -> Python para coleta por handshake da câmera.

    A conexão ``self.client`` é compartilhada para handshake, leitura do
    histórico e escrita de ACK/heartbeat. Assim evitamos abrir uma segunda
    sessão no PLC a cada disparo.
    """

    def __init__(
        self,
        plc: PlcConnCfg | None = None,
        hs: HandshakeLayout | None = None,
        poll_ms: int | None = None,
        heartbeat_s: float | None = None,
        data_dir: str | Path | None = None,
        *,
        camera_id: str | None = None,
        config: SystemConfig | None = None,
        config_path: str | Path | None = None,
    ) -> None:
        self.config = config or load_system_config(config_path)
        self.camera = resolve_camera(self.config, camera_id)
        self.plc = plc or self.config.plc
        self.hs = hs or self.camera.handshake
        self.poll_ms = max(20, int(poll_ms or self.config.runtime.poll_ms))
        self.heartbeat_s = max(0.2, float(heartbeat_s or self.config.runtime.heartbeat_s))

        self.collector = VSCamCollector(
            data_dir=data_dir or self.config.runtime.data_dir,
            camera_id=self.camera.id,
            config=self.config,
            plc=self.plc,
            camera=self.camera,
        )

        self.client = snap7.client.Client()
        self._plc_conn = PlcConn(ip=self.plc.ip, rack=self.plc.rack, slot=self.plc.slot)
        self._last_hb_time = 0.0
        self._app_hb_seq = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

        self.last_error: str | None = None
        self.last_message: str = "Aguardando inicialização"
        self.last_seq: int = 0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.is_running,
                "camera_id": self.camera.id,
                "history_db": self.camera.history.db_number,
                "history_start": self.camera.history.db_start,
                "handshake_db": self.hs.db_number,
                "handshake_start": self.hs.db_start,
                "last_seq": self.last_seq,
                "last_message": self.last_message,
                "last_error": self.last_error,
            }

    def connect(self) -> None:
        ensure_connected(self.client, self._plc_conn)

    def disconnect(self) -> None:
        disconnect_plc(self.client)

    def _read_handshake(self) -> tuple[int, int, int, int]:
        raw = bytearray(
            self.client.db_read(
                self.hs.db_number,
                self.hs.db_start,
                self.hs.total_size,
            )
        )
        new_seq = get_dint(raw, self.hs.ofs_new_seq)
        plc_hb = get_dint(raw, self.hs.ofs_plc_hb)
        app_ack = get_dint(raw, self.hs.ofs_app_ack)
        app_hb = get_dint(raw, self.hs.ofs_app_hb)
        return new_seq, plc_hb, app_ack, app_hb

    def _write_dint_at(self, db_offset_abs: int, value: int) -> None:
        buf = bytearray(4)
        set_dint(buf, 0, int(value))
        self.client.db_write(self.hs.db_number, db_offset_abs, buf)

    def _write_app_ack(self, ack_seq: int) -> None:
        self._write_dint_at(self.hs.db_start + self.hs.ofs_app_ack, ack_seq)

    def _write_app_hb(self, hb_seq: int) -> None:
        self._write_dint_at(self.hs.db_start + self.hs.ofs_app_hb, hb_seq)

    def _heartbeat_if_needed(self) -> None:
        now = time.time()
        if (now - self._last_hb_time) >= self.heartbeat_s:
            if self._app_hb_seq >= 2_147_483_647:
                self._app_hb_seq = 1
            else:
                self._app_hb_seq += 1
            self._write_app_hb(self._app_hb_seq)
            self._last_hb_time = now

    def run_forever(self) -> None:
        backoff = 0.2

        while not self._stop_event.is_set():
            try:
                self.connect()
                self._heartbeat_if_needed()
                new_seq, _plc_hb, app_ack, _app_hb = self._read_handshake()

                if new_seq != app_ack:
                    result = self.collector.collect_once(client=self.client)
                    if result.ok:
                        self._write_app_ack(new_seq)
                        with self._lock:
                            self.last_seq = new_seq
                            self.last_message = f"{self.camera.id} | Seq={new_seq} | {result.message}"
                            self.last_error = None
                        print(f"[TRIGGER] {self.last_message}")
                    else:
                        with self._lock:
                            self.last_message = f"{self.camera.id} | Falha em Seq={new_seq}"
                            self.last_error = result.message
                        print(f"[TRIGGER][ERRO] Seq={new_seq} | {result.message}")

                time.sleep(self.poll_ms / 1000.0)
                backoff = 0.2
            except Exception as exc:
                msg = str(exc)
                with self._lock:
                    self.last_message = f"{self.camera.id} | Erro de comunicação (reconectando)"
                    self.last_error = msg
                print(f"[TRIGGER][EXC] {msg} (reconectando em {backoff:.1f}s)")
                self.disconnect()
                time.sleep(backoff)
                backoff = min(5.0, backoff * 1.6)

        self.disconnect()

    def start_background(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self.run_forever,
            daemon=True,
            name=f"VSCamTriggerListener-{self.camera.id}",
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
