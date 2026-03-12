from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Optional

import matplotlib.pyplot as plt
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from vscam.storage.json_store import read_jsonl, resolve_daily_file_for_read


def _load_df_from_jsonl(jsonl_path: Path) -> pd.DataFrame:
    rows = read_jsonl(jsonl_path)
    if not rows:
        return pd.DataFrame(columns=["ts", "idx", "x", "y", "angulo"])

    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["ts"], errors="coerce")
    df["x"] = pd.to_numeric(df["x"], errors="coerce")
    df["y"] = pd.to_numeric(df["y"], errors="coerce")
    df["angulo"] = pd.to_numeric(df["angulo"], errors="coerce")
    df = df.dropna(subset=["ts", "x", "y", "angulo"]).copy()
    df = df.sort_values("ts").reset_index(drop=True)
    return df


def _build_chart_png(df: pd.DataFrame, output_png: Path) -> None:
    output_png.parent.mkdir(parents=True, exist_ok=True)
    plt.figure(figsize=(10, 4.8))
    plt.plot(df["ts"], df["x"], label="X")
    plt.plot(df["ts"], df["y"], label="Y")
    plt.plot(df["ts"], df["angulo"], label="Angulo")
    plt.xlabel("Timestamp")
    plt.ylabel("Valor")
    plt.title("Tendencia de X / Y / Angulo")
    plt.legend()
    plt.xticks(rotation=25)
    plt.tight_layout()
    plt.savefig(output_png, dpi=140)
    plt.close()


def _summary_table(df: pd.DataFrame) -> list[list[str]]:
    total = len(df)
    if total == 0:
        return [["Campo", "Valor"], ["Registros", "0"]]

    ts_ini = df["ts"].min().strftime("%Y-%m-%d %H:%M")
    ts_fim = df["ts"].max().strftime("%Y-%m-%d %H:%M")
    return [
        ["Campo", "Valor"],
        ["Registros", str(total)],
        ["Inicio", ts_ini],
        ["Fim", ts_fim],
        ["X medio", f"{df['x'].mean():.4f}"],
        ["Y medio", f"{df['y'].mean():.4f}"],
        ["Angulo medio", f"{df['angulo'].mean():.4f}"],
        ["X min / max", f"{df['x'].min():.4f} / {df['x'].max():.4f}"],
        ["Y min / max", f"{df['y'].min():.4f} / {df['y'].max():.4f}"],
        ["Ang min / max", f"{df['angulo'].min():.4f} / {df['angulo'].max():.4f}"],
    ]


def _last_rows_table(df: pd.DataFrame, limit: int = 20) -> list[list[str]]:
    header = ["Timestamp", "Idx", "X", "Y", "Angulo"]
    if len(df) == 0:
        return [header, ["-", "-", "-", "-", "-"]]

    tail = df.tail(limit).copy()
    tail["ts"] = tail["ts"].dt.strftime("%Y-%m-%d %H:%M")
    rows = [header]
    for _, row in tail.iterrows():
        rows.append(
            [
                str(row["ts"]),
                str(int(row["idx"])) if pd.notna(row["idx"]) else "-",
                f"{float(row['x']):.4f}",
                f"{float(row['y']):.4f}",
                f"{float(row['angulo']):.4f}",
            ]
        )
    return rows


def generate_daily_pdf(
    target_day: Optional[date] = None,
    data_dir: str | Path = "data",
    reports_dir: str | Path = "reports",
    camera_id: str | None = None,
) -> Path:
    day = target_day or date.today()

    jsonl_path = resolve_daily_file_for_read(
        base_dir=data_dir,
        day=day,
        camera_id=camera_id,
    )
    reports_root = Path(reports_dir)
    reports_root.mkdir(parents=True, exist_ok=True)
    images_dir = reports_root / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    file_stub = f"relatorio_{camera_id}_{day.isoformat()}" if camera_id else f"relatorio_{day.isoformat()}"
    pdf_path = reports_root / f"{file_stub}.pdf"
    chart_path = images_dir / f"chart_{camera_id}_{day.isoformat()}.png" if camera_id else images_dir / f"chart_{day.isoformat()}.png"

    df = _load_df_from_jsonl(jsonl_path)
    if len(df) > 0:
        _build_chart_png(df, chart_path)

    title = f"Relatorio VS Cam - {camera_id or 'camera ativa'} - {day.isoformat()}"
    doc = SimpleDocTemplate(
        str(pdf_path),
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        title=title,
    )

    styles = getSampleStyleSheet()
    story = [Paragraph(f"<b>{title}</b>", styles["Title"]), Spacer(1, 6)]

    if jsonl_path.exists():
        story.append(Paragraph(f"Fonte de dados: {jsonl_path}", styles["Normal"]))
    else:
        story.append(Paragraph("Fonte de dados: arquivo JSONL do dia nao encontrado", styles["Normal"]))

    story.append(Spacer(1, 8))
    story.append(Paragraph("<b>Resumo</b>", styles["Heading2"]))
    summary_tbl = Table(_summary_table(df), colWidths=[55 * mm, 110 * mm])
    summary_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(summary_tbl)
    story.append(Spacer(1, 10))

    story.append(Paragraph("<b>Grafico de tendencia</b>", styles["Heading2"]))
    if len(df) > 0 and chart_path.exists():
        story.append(RLImage(str(chart_path), width=175 * mm, height=84 * mm))
    else:
        story.append(Paragraph("Sem dados para gerar grafico.", styles["Normal"]))
    story.append(Spacer(1, 10))

    story.append(Paragraph("<b>Ultimas leituras</b>", styles["Heading2"]))
    rows_tbl = Table(
        _last_rows_table(df, limit=20),
        colWidths=[50 * mm, 20 * mm, 35 * mm, 35 * mm, 35 * mm],
        repeatRows=1,
    )
    rows_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.append(rows_tbl)

    doc.build(story)
    return pdf_path


def find_latest_pdf_report(
    reports_dir: str | Path = "reports",
    camera_id: str | None = None,
) -> Path | None:
    """Retorna o PDF mais recente já salvo em disco.

    Quando ``camera_id`` for informado, prioriza arquivos no padrão
    ``relatorio_<camera_id>_YYYY-MM-DD.pdf``.
    """

    root = Path(reports_dir)
    if not root.exists():
        return None

    pattern = f"relatorio_{camera_id}_*.pdf" if camera_id else "relatorio_*.pdf"
    candidates = [path for path in root.glob(pattern) if path.is_file()]
    if not candidates:
        return None

    return max(candidates, key=lambda path: path.stat().st_mtime)
