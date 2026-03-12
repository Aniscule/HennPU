from __future__ import annotations

"""Compatibilidade retroativa para o antigo camera_registry.

O projeto passou a concentrar toda a configuração em ``vscam.config``.
Este módulo permanece apenas como ponte para imports legados.
"""

from vscam.config import CameraCfg, PlcConnCfg, SystemConfig, get_enabled_cameras as _get_enabled
from vscam.config import load_system_config


CameraRegistry = SystemConfig


def load_camera_registry(path: str | None = None) -> CameraRegistry:
    return load_system_config(path)


def get_enabled_cameras(path: str | None = None) -> tuple[PlcConnCfg, list[CameraCfg]]:
    config = load_system_config(path)
    return config.plc, _get_enabled(config)
