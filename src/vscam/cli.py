from __future__ import annotations

import time
from pathlib import Path

import typer

from vscam.config import load_system_config, resolve_camera, validate_system_config
from vscam.services.collector import VSCamCollector

app = typer.Typer(help="Ferramentas de operação e diagnóstico do VSCam.")


@app.command()
def validate_config(config_path: str | None = None) -> None:
    """Valida a configuração consolidada do sistema."""
    config = load_system_config(config_path)
    issues = validate_system_config(config)

    typer.echo(f"Arquivo: {config.config_path}")
    typer.echo(
        f"PLC: {config.plc.ip} / rack {config.plc.rack} / slot {config.plc.slot}"
    )

    active_camera = resolve_camera(config)
    typer.echo(
        f"Câmera ativa: {active_camera.id} | histórico DB{active_camera.history.db_number} @ {active_camera.history.db_start} | handshake DB{active_camera.handshake.db_number} @ {active_camera.handshake.db_start}"
    )
    typer.echo(
        f"Produção: DB{config.production.layout.db_number} @ {config.production.layout.db_start} | handshake DB{config.production.handshake.db_number} @ {config.production.handshake.db_start}"
    )

    if issues:
        typer.secho("Configuração inválida:", fg=typer.colors.RED, bold=True)
        for issue in issues:
            typer.echo(f"- {issue}")
        raise typer.Exit(code=1)

    typer.secho("Configuração válida.", fg=typer.colors.GREEN)


@app.command()
def collect(
    camera_id: str | None = typer.Option(None, help="Id da câmera configurada."),
    config_path: str | None = typer.Option(None, help="Caminho do JSON de configuração."),
    data_dir: str | None = typer.Option(None, help="Sobrescreve o diretório de dados."),
    every_s: int = typer.Option(0, help="Intervalo em segundos; 0 executa apenas uma vez."),
) -> None:
    """Executa coleta manual usando a configuração central."""
    config = load_system_config(config_path)
    collector = VSCamCollector(
        data_dir=Path(data_dir) if data_dir else None,
        camera_id=camera_id,
        config=config,
    )

    while True:
        result = collector.collect_once()
        if result.ok:
            typer.secho(result.message, fg=typer.colors.GREEN)
            typer.echo(f"Arquivo: {result.file_path}")
        else:
            typer.secho(result.message, fg=typer.colors.RED)

        if every_s <= 0:
            break
        time.sleep(every_s)


if __name__ == "__main__":
    app()
