from __future__ import annotations

"""Utilitários de diálogo nativo para execução local do Streamlit."""

from pathlib import Path
import shutil


def save_file_with_dialog(
    source_path: str | Path,
    *,
    title: str = "Salvar arquivo",
    suggested_name: str | None = None,
    filetypes: list[tuple[str, str]] | None = None,
) -> tuple[bool, str]:
    """Abre um diálogo nativo para salvar uma cópia de um arquivo existente.

    Args:
        source_path: Arquivo de origem já existente em disco.
        title: Título da janela de salvar.
        suggested_name: Nome sugerido para o arquivo de destino.
        filetypes: Lista opcional de filtros no formato do tkinter.

    Returns:
        Tupla ``(ok, mensagem)``. Quando ``ok`` for ``True``, a mensagem
        contém o caminho final salvo.
    """

    src = Path(source_path)
    if not src.exists():
        return False, f"Arquivo não encontrado: {src}"

    filters = filetypes or [
        ("PDF", "*.pdf"),
        ("Todos os arquivos", "*.*"),
    ]

    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass

        destination = filedialog.asksaveasfilename(
            title=title,
            defaultextension=src.suffix or ".pdf",
            initialfile=suggested_name or src.name,
            filetypes=filters,
        )
        root.update_idletasks()
        root.destroy()
    except Exception as exc:
        return False, f"Falha ao abrir o diálogo de salvar: {exc}"

    if not destination:
        return False, "Operação cancelada pelo usuário."

    try:
        shutil.copy2(src, destination)
    except Exception as exc:
        return False, f"Falha ao salvar o arquivo no destino escolhido: {exc}"

    return True, str(Path(destination))
