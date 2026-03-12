from __future__ import annotations

"""Configuração central do projeto VSCam.

Este módulo concentra toda a resolução de configuração operacional do sistema:
- conexão com o PLC;
- câmeras e seus layouts de histórico/handshake;
- layout da produção;
- parâmetros de runtime.

A aplicação inteira deve consumir estes dataclasses e helpers para evitar
hardcodes distribuídos entre UI, listeners, CLI e serviços.
"""

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import sys
from typing import Any


DEFAULT_CONFIG_REL_PATH = Path("config") / "cameras.json"


class ConfigError(RuntimeError):
    """Erro de configuração operacional do sistema."""


@dataclass(frozen=True)
class PlcConnCfg:
    """Parâmetros de conexão TCP/IP com o PLC."""

    ip: str
    rack: int = 0
    slot: int = 1


@dataclass(frozen=True)
class HandshakeLayout:
    """Layout de handshake baseado em 4 DINTs.

    Todos os offsets ``ofs_*`` são relativos ao ``db_start``.
    """

    db_number: int
    db_start: int
    ofs_new_seq: int = 0
    ofs_plc_hb: int = 4
    ofs_app_ack: int = 8
    ofs_app_hb: int = 12
    total_size: int = 16


@dataclass(frozen=True)
class CameraHistoryCfg:
    """Mapeamento do buffer de histórico da câmera no PLC."""

    db_number: int
    db_start: int
    max_records: int = 100


@dataclass(frozen=True)
class CameraCfg:
    """Configuração completa de uma câmera."""

    id: str
    enabled: bool
    history: CameraHistoryCfg
    handshake: HandshakeLayout


@dataclass(frozen=True)
class ProductionDbLayout:
    """Mapeamento da DB de produção."""

    db_number: int = 1510
    db_start: int = 6
    hourly_start: int = 0
    hourly_count: int = 24
    total_t1_ofs: int = 48
    total_t2_ofs: int = 50
    total_t3_ofs: int = 52
    read_size: int = 54


@dataclass(frozen=True)
class ProductionCfg:
    """Configuração operacional da captura de produção."""

    enabled: bool = True
    handshake: HandshakeLayout = field(
        default_factory=lambda: HandshakeLayout(
            db_number=1510,
            db_start=192,
            ofs_new_seq=0,
            ofs_plc_hb=4,
            ofs_app_ack=8,
            ofs_app_hb=12,
            total_size=16,
        )
    )
    layout: ProductionDbLayout = field(default_factory=ProductionDbLayout)


@dataclass(frozen=True)
class RuntimeCfg:
    """Parâmetros de runtime da aplicação."""

    active_camera_id: str | None = None
    data_dir: str = "data"
    reports_dir: str = "reports"
    poll_ms: int = 100
    heartbeat_s: float = 1.0


@dataclass(frozen=True)
class SystemConfig:
    """Configuração raiz da aplicação."""

    plc: PlcConnCfg
    cameras: list[CameraCfg]
    runtime: RuntimeCfg = field(default_factory=RuntimeCfg)
    production: ProductionCfg = field(default_factory=ProductionCfg)
    config_path: str | None = None


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def resolve_config_path(path: str | Path | None = None) -> Path:
    """Resolve o caminho do arquivo de configuração.

    Ordem de prioridade:
    1. caminho explícito;
    2. variável de ambiente ``VSCAM_CONFIG``;
    3. ``./config/cameras.json`` no diretório corrente;
    4. ``config/cameras.json`` ao lado do executável;
    5. ``config/cameras.json`` na raiz do projeto.
    """

    candidates: list[Path] = []

    if path is not None:
        candidates.append(Path(path))

    env_path = os.getenv("VSCAM_CONFIG")
    if env_path:
        candidates.append(Path(env_path))

    candidates.append(Path.cwd() / DEFAULT_CONFIG_REL_PATH)
    candidates.append(_app_dir() / DEFAULT_CONFIG_REL_PATH)
    candidates.append(_project_root() / DEFAULT_CONFIG_REL_PATH)

    seen: set[str] = set()
    normalized_candidates: list[Path] = []
    for candidate in candidates:
        candidate_str = str(candidate)
        if candidate_str in seen:
            continue
        seen.add(candidate_str)
        normalized_candidates.append(candidate)

    for candidate in normalized_candidates:
        if candidate.exists():
            return candidate.resolve()

    return normalized_candidates[0].resolve()


def _parse_plc(raw: dict[str, Any]) -> PlcConnCfg:
    return PlcConnCfg(
        ip=str(raw["ip"]),
        rack=int(raw.get("rack", 0)),
        slot=int(raw.get("slot", 1)),
    )


def _parse_handshake(raw: dict[str, Any]) -> HandshakeLayout:
    return HandshakeLayout(
        db_number=int(raw["db_number"]),
        db_start=int(raw["db_start"]),
        ofs_new_seq=int(raw.get("ofs_new_seq", 0)),
        ofs_plc_hb=int(raw.get("ofs_plc_hb", 4)),
        ofs_app_ack=int(raw.get("ofs_app_ack", 8)),
        ofs_app_hb=int(raw.get("ofs_app_hb", 12)),
        total_size=int(raw.get("total_size", 16)),
    )


def _parse_camera(raw: dict[str, Any]) -> CameraCfg:
    history_raw = raw["history"]
    return CameraCfg(
        id=str(raw["id"]),
        enabled=bool(raw.get("enabled", True)),
        history=CameraHistoryCfg(
            db_number=int(history_raw["db_number"]),
            db_start=int(history_raw["db_start"]),
            max_records=int(history_raw.get("max_records", 100)),
        ),
        handshake=_parse_handshake(raw["handshake"]),
    )


def _parse_runtime(raw: dict[str, Any] | None) -> RuntimeCfg:
    data = raw or {}
    return RuntimeCfg(
        active_camera_id=(
            str(data["active_camera_id"]) if data.get("active_camera_id") not in (None, "") else None
        ),
        data_dir=str(data.get("data_dir", "data")),
        reports_dir=str(data.get("reports_dir", "reports")),
        poll_ms=int(data.get("poll_ms", 100)),
        heartbeat_s=float(data.get("heartbeat_s", 1.0)),
    )


def _parse_production(raw: dict[str, Any] | None) -> ProductionCfg:
    data = raw or {}
    handshake_raw = data.get(
        "handshake",
        {
            "db_number": 1510,
            "db_start": 192,
            "ofs_new_seq": 0,
            "ofs_plc_hb": 4,
            "ofs_app_ack": 8,
            "ofs_app_hb": 12,
            "total_size": 16,
        },
    )
    layout_raw = data.get(
        "layout",
        {
            "db_number": 1510,
            "db_start": 6,
            "hourly_start": 0,
            "hourly_count": 24,
            "total_t1_ofs": 48,
            "total_t2_ofs": 50,
            "total_t3_ofs": 52,
            "read_size": 54,
        },
    )
    return ProductionCfg(
        enabled=bool(data.get("enabled", True)),
        handshake=_parse_handshake(handshake_raw),
        layout=ProductionDbLayout(
            db_number=int(layout_raw.get("db_number", 1510)),
            db_start=int(layout_raw.get("db_start", 6)),
            hourly_start=int(layout_raw.get("hourly_start", 0)),
            hourly_count=int(layout_raw.get("hourly_count", 24)),
            total_t1_ofs=int(layout_raw.get("total_t1_ofs", 48)),
            total_t2_ofs=int(layout_raw.get("total_t2_ofs", 50)),
            total_t3_ofs=int(layout_raw.get("total_t3_ofs", 52)),
            read_size=int(layout_raw.get("read_size", 54)),
        ),
    )


def build_system_config(
    raw: dict[str, Any],
    *,
    config_path: str | Path | None = None,
) -> SystemConfig:
    """Monta e valida uma ``SystemConfig`` a partir de um dicionário bruto."""

    cameras = [_parse_camera(item) for item in raw.get("cameras", [])]
    cfg = SystemConfig(
        plc=_parse_plc(raw["plc"]),
        cameras=cameras,
        runtime=_parse_runtime(raw.get("runtime")),
        production=_parse_production(raw.get("production")),
        config_path=str(config_path) if config_path is not None else None,
    )
    validate_system_config(cfg, raise_on_error=True)
    return cfg


def load_system_config(path: str | Path | None = None) -> SystemConfig:
    """Carrega a configuração operacional do sistema."""

    cfg_path = resolve_config_path(path)
    if not cfg_path.exists():
        raise ConfigError(f"Arquivo de configuração não encontrado: {cfg_path}")

    with cfg_path.open("r", encoding="utf-8") as file:
        raw = json.load(file)

    return build_system_config(raw, config_path=cfg_path)


def system_config_to_dict(config: SystemConfig) -> dict[str, Any]:
    """Converte o dataclass raiz em dicionário serializável."""

    data = asdict(config)
    data.pop("config_path", None)
    return data


def save_system_config(config: SystemConfig, path: str | Path | None = None) -> Path:
    """Persiste a configuração em JSON."""

    target = resolve_config_path(path or config.config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as file:
        json.dump(system_config_to_dict(config), file, ensure_ascii=False, indent=2)
    return target


def get_enabled_cameras(config: SystemConfig) -> list[CameraCfg]:
    """Retorna apenas as câmeras habilitadas."""

    return [camera for camera in config.cameras if camera.enabled]


def resolve_camera(config: SystemConfig, camera_id: str | None = None) -> CameraCfg:
    """Resolve a câmera solicitada ou a câmera ativa do runtime."""

    target_id = camera_id or config.runtime.active_camera_id

    if target_id:
        for camera in config.cameras:
            if camera.id == target_id:
                if not camera.enabled:
                    raise ConfigError(f"Câmera '{target_id}' está desabilitada na configuração.")
                return camera
        raise ConfigError(f"Câmera '{target_id}' não encontrada na configuração.")

    enabled = get_enabled_cameras(config)
    if not enabled:
        raise ConfigError("Nenhuma câmera habilitada foi encontrada na configuração.")

    return enabled[0]


def validate_system_config(
    config: SystemConfig,
    *,
    raise_on_error: bool = False,
) -> list[str]:
    """Valida a configuração consolidada do sistema.

    A função verifica integridade estrutural, tipos numéricos esperados e
    inconsistências frequentes de mapeamento.
    """

    issues: list[str] = []

    if not config.plc.ip:
        issues.append("PLC.ip não pode estar vazio.")

    if config.plc.rack < 0:
        issues.append("PLC.rack não pode ser negativo.")

    if config.plc.slot < 0:
        issues.append("PLC.slot não pode ser negativo.")

    if config.runtime.poll_ms < 20:
        issues.append("runtime.poll_ms deve ser >= 20 ms.")

    if config.runtime.heartbeat_s <= 0:
        issues.append("runtime.heartbeat_s deve ser > 0.")

    if not config.cameras:
        issues.append("A configuração deve conter ao menos uma câmera.")

    camera_ids: set[str] = set()
    enabled_count = 0

    for camera in config.cameras:
        if not camera.id:
            issues.append("Há uma câmera sem id definido.")
            continue

        if camera.id in camera_ids:
            issues.append(f"Id de câmera duplicado: {camera.id}.")
        camera_ids.add(camera.id)

        if camera.enabled:
            enabled_count += 1

        if camera.history.db_number <= 0:
            issues.append(f"{camera.id}: history.db_number deve ser > 0.")
        if camera.history.db_start < 0:
            issues.append(f"{camera.id}: history.db_start não pode ser negativo.")
        if camera.history.max_records <= 0:
            issues.append(f"{camera.id}: history.max_records deve ser > 0.")

        if camera.handshake.db_number <= 0:
            issues.append(f"{camera.id}: handshake.db_number deve ser > 0.")
        if camera.handshake.db_start < 0:
            issues.append(f"{camera.id}: handshake.db_start não pode ser negativo.")
        if camera.handshake.total_size < 16:
            issues.append(f"{camera.id}: handshake.total_size deve ser >= 16 bytes.")

        max_hs_ofs = max(
            camera.handshake.ofs_new_seq,
            camera.handshake.ofs_plc_hb,
            camera.handshake.ofs_app_ack,
            camera.handshake.ofs_app_hb,
        )
        if max_hs_ofs + 4 > camera.handshake.total_size:
            issues.append(
                f"{camera.id}: handshake.total_size não cobre todos os DINTs configurados."
            )

    if enabled_count == 0:
        issues.append("Nenhuma câmera está habilitada.")

    if config.runtime.active_camera_id:
        if config.runtime.active_camera_id not in camera_ids:
            issues.append(
                "runtime.active_camera_id referencia uma câmera inexistente."
            )
        else:
            for camera in config.cameras:
                if camera.id == config.runtime.active_camera_id and not camera.enabled:
                    issues.append(
                        "runtime.active_camera_id referencia uma câmera desabilitada."
                    )
                    break

    production = config.production
    if production.enabled:
        if production.handshake.db_number <= 0:
            issues.append("production.handshake.db_number deve ser > 0.")
        if production.handshake.db_start < 0:
            issues.append("production.handshake.db_start não pode ser negativo.")
        if production.layout.db_number <= 0:
            issues.append("production.layout.db_number deve ser > 0.")
        if production.layout.db_start < 0:
            issues.append("production.layout.db_start não pode ser negativo.")
        if production.layout.hourly_count <= 0:
            issues.append("production.layout.hourly_count deve ser > 0.")
        if production.layout.read_size <= 0:
            issues.append("production.layout.read_size deve ser > 0.")
        needed_prod_size = max(
            production.layout.hourly_start + (production.layout.hourly_count * 2),
            production.layout.total_t1_ofs + 2,
            production.layout.total_t2_ofs + 2,
            production.layout.total_t3_ofs + 2,
        )
        if production.layout.read_size < needed_prod_size:
            issues.append(
                "production.layout.read_size não cobre todos os campos configurados."
            )

    if raise_on_error and issues:
        raise ConfigError("Configuração inválida:\n- " + "\n- ".join(issues))

    return issues
