from __future__ import annotations

from pathlib import Path
import sys

from vscam.config import load_system_config
from vscam.services.collector import VSCamCollector


def print_result(result) -> None:
    print("=" * 60)
    print("RESULTADO DA COLETA")
    print("=" * 60)
    print("Camera:     ", result.camera_id)
    print("OK:         ", result.ok)
    print("Triggered:   ", result.triggered)
    print("Mensagem:    ", result.message)
    print("Arquivo:     ", result.file_path)
    print("Input total: ", result.input_total)
    print("Validos:     ", result.valid_total)
    print("Gravados:    ", result.written)
    print("Duplicados:  ", result.duplicates_skipped)
    print("Descartados: ", result.discarded_total)
    print("Stats:       ", result.stats)
    print("=" * 60)


def main() -> int:
    try:
        config = load_system_config()
        collector = VSCamCollector(data_dir=Path(config.runtime.data_dir), config=config)
        result = collector.collect_once()
        print_result(result)
        return 0 if result.ok else 1
    except KeyboardInterrupt:
        print("\nInterrompido pelo usuário.")
        return 130
    except Exception as exc:
        print(f"Erro inesperado em run_collect_once: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
