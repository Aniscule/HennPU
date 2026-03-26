from __future__ import annotations

# ============================================================
# VS CAM DASHBOARD
# Aplicação Streamlit para:
#   1) Monitoramento de leituras da câmera (JSONL)
#   2) Trigger listener da câmera (PLC -> Python)
#   3) Trigger listener da produção (PLC -> Python)
#   4) Dashboard de produção horária e totais por turno
#   5) Geração de relatório PDF (câmera)
# ============================================================

# ============================================================
# IMPORTS
# ============================================================
import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from vscam.config import (
    CameraCfg,
    ConfigError,
    SystemConfig,
    build_system_config,
    load_system_config,
    resolve_camera,
    save_system_config,
    system_config_to_dict,
    validate_system_config,
)
from vscam.db.repositories.alarms_repository import AlarmsRepository
from vscam.db.repositories.production_repository import ProductionRepository
from vscam.db.sql_server import SqlServerClient, SqlServerError
from vscam.plc.production_reader import ProductionReader
from vscam.reports.pdf_report import find_latest_pdf_report, generate_daily_pdf
from vscam.services.collector import VSCamCollector
from vscam.services.production_trigger_listener import ProductionTriggerListener
from vscam.services.trigger_listener import TriggerListener
from vscam.storage.json_store import clear_daily_history, read_jsonl, resolve_daily_file_for_read
from vscam.utils.desktop_dialogs import save_file_with_dialog

# ============================================================
# CONFIGURAÇÃO GERAL DA UI
# ============================================================
st.set_page_config(page_title="VS Cam Dashboard", layout="wide")

SYSTEM_CONFIG: SystemConfig = load_system_config()
CONFIG_ISSUES = validate_system_config(SYSTEM_CONFIG)
ACTIVE_CAMERA: CameraCfg = resolve_camera(SYSTEM_CONFIG)

DATA_DIR = Path(SYSTEM_CONFIG.runtime.data_dir)
REPORTS_DIR = Path(SYSTEM_CONFIG.runtime.reports_dir)


# ============================================================
# FACTORIES CACHEADAS (SINGLETONS)
# ============================================================
@st.cache_resource
def get_trigger_listener() -> TriggerListener:
    listener = TriggerListener(
        config=SYSTEM_CONFIG,
        camera_id=ACTIVE_CAMERA.id,
        data_dir=DATA_DIR,
    )
    listener.start_background()
    return listener


@st.cache_resource
def get_production_trigger_listener() -> ProductionTriggerListener:
    listener = ProductionTriggerListener(config=SYSTEM_CONFIG)
    listener.start_background()
    return listener


@st.cache_resource
def get_manual_collector() -> VSCamCollector:
    return VSCamCollector(
        data_dir=DATA_DIR,
        camera_id=ACTIVE_CAMERA.id,
        config=SYSTEM_CONFIG,
    )


@st.cache_resource
def get_production_reader() -> ProductionReader:
    return ProductionReader(
        plc=SYSTEM_CONFIG.plc,
        layout=SYSTEM_CONFIG.production.layout,
    )


@st.cache_resource
def get_sql_client() -> SqlServerClient | None:
    if not SYSTEM_CONFIG.database.enabled:
        return None
    return SqlServerClient(SYSTEM_CONFIG.database)


@st.cache_resource
def get_production_repository() -> ProductionRepository | None:
    sql = get_sql_client()
    if sql is None:
        return None
    return ProductionRepository(sql)


@st.cache_resource
def get_alarms_repository() -> AlarmsRepository | None:
    sql = get_sql_client()
    if sql is None:
        return None
    return AlarmsRepository(sql)


# ============================================================
# FUNÇÕES AUXILIARES - DADOS
# ============================================================
def load_today_camera_df() -> pd.DataFrame:
    """Lê o arquivo JSONL do dia da câmera ativa e retorna DataFrame saneado."""
    file_path = resolve_daily_file_for_read(
        base_dir=DATA_DIR,
        camera_id=ACTIVE_CAMERA.id,
    )
    rows = read_jsonl(file_path)

    if not rows:
        return pd.DataFrame(columns=["ts", "idx", "x", "y", "angulo"])

    df = pd.DataFrame(rows)
    if "ts" in df.columns:
        df["ts"] = pd.to_datetime(df["ts"], errors="coerce")
    for col in ["x", "y", "angulo"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["ts", "x", "y", "angulo"]).copy()
    df = df.sort_values("ts").reset_index(drop=True)
    return df


def _normalize_production_payload(payload: dict | None) -> dict | None:
    if payload is None:
        return None

    hourly_raw = payload.get("hourly")
    totals_raw = payload.get("totals")

    hourly = list(hourly_raw) if hourly_raw is not None else []
    totals = dict(totals_raw) if totals_raw is not None else {"t1": 0, "t2": 0, "t3": 0}

    for key in ("t1", "t2", "t3"):
        totals[key] = int(totals.get(key, 0) or 0)

    return {"hourly": [int(v) for v in hourly], "totals": totals}


def _load_production_from_db() -> tuple[dict | None, str | None]:
    if not SYSTEM_CONFIG.database.enabled:
        return None, None

    repo = get_production_repository()
    if repo is None:
        return None, None

    try:
        row = repo.get_current_state(SYSTEM_CONFIG.database.machine_code)
    except Exception as exc:
        return None, str(exc)

    if row is None:
        return None, None

    payload_json = row.get("PayloadJson")
    if not payload_json:
        return None, "ProductionCurrentState sem PayloadJson."

    try:
        payload = json.loads(payload_json)
    except Exception as exc:
        return None, f"Falha ao ler PayloadJson da produção: {exc}"

    normalized = _normalize_production_payload(payload)
    if normalized is None:
        return None, "Payload de produção vazio no banco."

    return normalized, None


def resolve_production_snapshot(
    prod_trigger_listener: ProductionTriggerListener,
) -> tuple[dict | None, str | None, str]:
    """
    Obtém snapshot de produção com prioridade para o SQL Server.

    Ordem:
      1) Banco (ProductionCurrentState)
      2) Listener por trigger
      3) Leitura direta da DB1510

    Retorna:
      (prod_data, prod_error, prod_source)
    """
    if not SYSTEM_CONFIG.production.enabled:
        return None, "Captura de produção desabilitada na configuração.", "desabilitado"

    prod_data, prod_error = _load_production_from_db()
    if prod_data is not None:
        return prod_data, None, "Banco SQL"
    if prod_error:
        db_error = prod_error
    else:
        db_error = None

    prod_svc = prod_trigger_listener.get_status()
    trigger_data = prod_svc.get("prod_snapshot")
    if trigger_data is not None:
        normalized = _normalize_production_payload(trigger_data)
        if normalized is not None:
            return normalized, db_error, "Listener PLC"

    fallback = get_production_reader().safe_read_snapshot()
    if fallback["ok"]:
        normalized = _normalize_production_payload(fallback["data"])
        return normalized, db_error, "Leitura direta PLC"

    if db_error and fallback["error"]:
        return None, f"SQL: {db_error} | PLC: {fallback['error']}", "erro"
    if db_error:
        return None, f"SQL: {db_error}", "erro"
    return None, fallback["error"], "erro"


# ============================================================
# FUNÇÕES AUXILIARES - RENDERIZAÇÃO (SIDEBAR)
# ============================================================
def render_sidebar_services(
    cam_listener: TriggerListener,
    prod_listener: ProductionTriggerListener,
) -> None:
    """Renderiza status dos serviços e o mapeamento ativo."""
    svc = cam_listener.get_status()

    st.sidebar.subheader("Servico PLC")
    if svc["running"]:
        st.sidebar.success(f"Trigger listener ativo ({svc['camera_id']})")
    else:
        st.sidebar.error(f"Trigger listener parado ({svc['camera_id']})")

    st.sidebar.caption(f"Ultimo Seq: {svc['last_seq']}")
    st.sidebar.caption(svc["last_message"])
    st.sidebar.caption(
        f"Hist: DB{svc['history_db']} @ {svc['history_start']} | HS: DB{svc['handshake_db']} @ {svc['handshake_start']}"
    )

    if svc["last_error"]:
        st.sidebar.warning(svc["last_error"])

    st.sidebar.divider()

    prod_svc = prod_listener.get_status()

    st.sidebar.subheader("Servico Producao")
    if not SYSTEM_CONFIG.production.enabled:
        st.sidebar.info("Captura de produção desabilitada")
    elif prod_svc["running"]:
        st.sidebar.success("ProductionTriggerListener ativo")
    else:
        st.sidebar.error("ProductionTriggerListener parado")

    st.sidebar.caption(f"Ultimo Seq Prod: {prod_svc['last_seq']}")
    st.sidebar.caption(prod_svc["last_message"])
    st.sidebar.caption(
        f"HS Prod: DB{prod_svc['handshake_db']} @ {prod_svc['handshake_start']} | Dados: DB{prod_svc['production_db']} @ {prod_svc['production_start']}"
    )

    if prod_svc["last_error"]:
        st.sidebar.warning(prod_svc["last_error"])
    if prod_svc.get("last_db_error"):
        st.sidebar.warning(f"SQL producao: {prod_svc['last_db_error']}")

    with st.sidebar.expander("Mapeamento ativo", expanded=False):
        mapping_md = (
            f"**Arquivo:** `{SYSTEM_CONFIG.config_path}`\n\n"
            f"**PLC:** {SYSTEM_CONFIG.plc.ip} / rack {SYSTEM_CONFIG.plc.rack} / slot {SYSTEM_CONFIG.plc.slot}\n\n"
            f"**Camera ativa:** {ACTIVE_CAMERA.id}\n"
            f"- Historico: DB{ACTIVE_CAMERA.history.db_number} @ {ACTIVE_CAMERA.history.db_start}\n"
            f"- Handshake: DB{ACTIVE_CAMERA.handshake.db_number} @ {ACTIVE_CAMERA.handshake.db_start}\n\n"
            f"**Producao:** DB{SYSTEM_CONFIG.production.layout.db_number} @ {SYSTEM_CONFIG.production.layout.db_start}\n"
            f"**Handshake producao:** DB{SYSTEM_CONFIG.production.handshake.db_number} @ {SYSTEM_CONFIG.production.handshake.db_start}"
        )
        st.markdown(mapping_md)

    if CONFIG_ISSUES:
        st.sidebar.error("Foram encontradas inconsistencias na configuracao.")
        with st.sidebar.expander("Detalhes da validacao", expanded=False):
            for issue in CONFIG_ISSUES:
                st.write(f"- {issue}")

    st.sidebar.divider()


def render_sidebar_actions() -> None:
    """Renderiza os controles gerais da sidebar."""

    collector = get_manual_collector()

    action_message = st.session_state.pop("sidebar_action_message", None)
    if action_message:
        level, message = action_message
        if level == "success":
            st.sidebar.success(message)
        elif level == "error":
            st.sidebar.error(message)
        else:
            st.sidebar.info(message)

    # ----------------------------
    # Coleta manual da câmera
    # ----------------------------
    if st.sidebar.button("Coletar agora"):
        result = collector.collect_once()
        if result.ok:
            st.sidebar.success(result.message)
        else:
            st.sidebar.error(result.message)

    st.sidebar.divider()

    # ----------------------------
    # Relatórios PDF
    # ----------------------------
    st.sidebar.subheader("Relatórios")

    if st.sidebar.button("Gerar relatório PDF do dia"):
        try:
            pdf_path = generate_daily_pdf(
                data_dir=DATA_DIR,
                reports_dir=REPORTS_DIR,
                camera_id=ACTIVE_CAMERA.id,
            )
            st.session_state["last_pdf_path"] = str(pdf_path)
            st.session_state["last_pdf_name"] = pdf_path.name
            st.sidebar.success(f"Relatório gerado e salvo em disco: {pdf_path}")
        except Exception as exc:
            st.sidebar.error(f"Falha ao gerar PDF: {exc}")

    pdf_path_str = st.session_state.get("last_pdf_path")
    pdf_path = Path(pdf_path_str) if pdf_path_str else None
    if (pdf_path is None or not pdf_path.exists()):
        fallback_pdf = find_latest_pdf_report(reports_dir=REPORTS_DIR, camera_id=ACTIVE_CAMERA.id)
        if fallback_pdf and fallback_pdf.exists():
            pdf_path = fallback_pdf
            st.session_state["last_pdf_path"] = str(fallback_pdf)
            st.session_state.setdefault("last_pdf_name", fallback_pdf.name)
    if pdf_path and pdf_path.exists():
        st.sidebar.caption(f"Último relatório: {pdf_path}")
        suggested_name = st.sidebar.text_input(
            "Nome do arquivo para salvar/baixar",
            value=st.session_state.get("last_pdf_name", pdf_path.name),
            key="last_pdf_name",
        ).strip() or pdf_path.name

        if st.sidebar.button("Salvar último relatório em...", key="save_last_report_dialog"):
            ok, message = save_file_with_dialog(
                pdf_path,
                title="Salvar último relatório PDF",
                suggested_name=suggested_name,
                filetypes=[("Arquivo PDF", "*.pdf"), ("Todos os arquivos", "*.*")],
            )
            if ok:
                st.sidebar.success(f"Relatório salvo em: {message}")
            else:
                if "cancelada" in message.lower():
                    st.sidebar.info(message)
                else:
                    st.sidebar.error(message)

        with pdf_path.open("rb") as file:
            st.sidebar.download_button(
                label="Baixar último PDF pelo navegador",
                data=file.read(),
                file_name=suggested_name,
                mime="application/pdf",
                key="download_last_pdf_button",
            )
        st.sidebar.caption(
            "O botão 'Salvar...' abre a janela do sistema para escolher a pasta. "
            "O download usa o navegador."
        )
    else:
        st.sidebar.info("Nenhum relatório foi gerado nesta sessão ainda.")

    st.sidebar.divider()

    # ----------------------------
    # Limpeza do histórico
    # ----------------------------
    st.sidebar.subheader("Histórico")
    st.sidebar.caption("Remove o arquivo JSONL do dia da câmera ativa.")
    confirm_clear = st.sidebar.checkbox(
        "Confirmo a limpeza do histórico do dia",
        value=False,
        key="confirm_clear_history_day",
    )
    if st.sidebar.button("Limpar histórico do dia", key="clear_history_day_button"):
        if not confirm_clear:
            st.sidebar.warning("Marque a confirmação antes de limpar o histórico do dia.")
        else:
            ok, message = clear_daily_history(
                base_dir=DATA_DIR,
                camera_id=ACTIVE_CAMERA.id,
            )
            st.session_state["confirm_clear_history_day"] = False
            if ok:
                st.session_state.pop("last_pdf_path", None)
                st.session_state["sidebar_action_message"] = ("success", message)
            else:
                st.session_state["sidebar_action_message"] = ("info", message)
            st.rerun()

    st.sidebar.divider()

    # ----------------------------
    # Auto refresh do dashboard
    # ----------------------------
    auto_refresh = st.sidebar.checkbox("Atualizacao automatica", value=True)
    refresh_sec = st.sidebar.slider("Intervalo (s)", min_value=1, max_value=10, value=2)

    if auto_refresh:
        st_autorefresh(interval=refresh_sec * 1000, key="autorefresh")
        st.sidebar.caption(f"Atualizando automaticamente a cada {refresh_sec}s")


# ============================================================
# FUNÇÕES AUXILIARES - RENDERIZAÇÃO (ABA CÂMERA)
# ============================================================
def render_tab_camera(df_cam: pd.DataFrame) -> None:
    """
    Aba da câmera:
    - métricas
    - filtros por período
    - tabela
    - tendência X/Y/Ângulo
    """
    # ----------------------------
    # Métricas de topo
    # ----------------------------
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Registros salvos (hoje)", len(df_cam))

    if len(df_cam) > 0:
        c2.metric("Ultimo X", f"{df_cam.iloc[-1]['x']:.3f}")
        c3.metric("Ultimo Y", f"{df_cam.iloc[-1]['y']:.3f}")
        c4.metric("Ultimo Angulo", f"{df_cam.iloc[-1]['angulo']:.3f}")
    else:
        c2.metric("Ultimo X", "-")
        c3.metric("Ultimo Y", "-")
        c4.metric("Ultimo Angulo", "-")

    # ----------------------------
    # Filtro por data/hora
    # ----------------------------
    st.subheader("Filtros")

    if len(df_cam) > 0:
        ts_min = df_cam["ts"].min()
        ts_max = df_cam["ts"].max()

        colf1, colf2 = st.columns(2)
        start_ts = colf1.datetime_input("Inicio", value=ts_min.to_pydatetime(), key="cam_start")
        end_ts = colf2.datetime_input("Fim", value=ts_max.to_pydatetime(), key="cam_end")

        df_view = df_cam[
            (df_cam["ts"] >= pd.Timestamp(start_ts)) &
            (df_cam["ts"] <= pd.Timestamp(end_ts))
        ].copy()
    else:
        df_view = df_cam.copy()

    # ----------------------------
    # Tabela de leituras
    # ----------------------------
    st.subheader("Ultimas leituras")

    if len(df_view) > 0:
        table_df = df_view.copy()
        table_df["ts"] = table_df["ts"].dt.strftime("%Y-%m-%d %H:%M")

        st.dataframe(
            table_df[["ts", "idx", "x", "y", "angulo"]].tail(100),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("Nenhum dado disponivel no arquivo JSONL de hoje.")

    # ----------------------------
    # Gráfico de tendência
    # ----------------------------
    st.subheader("Tendencia (X / Y / Angulo)")

    if len(df_view) > 0:
        chart_df = df_view.set_index("ts")[["x", "y", "angulo"]]
        st.line_chart(chart_df, width="stretch")
    else:
        st.info("Sem dados para plotar.")


# ============================================================
# FUNÇÕES AUXILIARES - RENDERIZAÇÃO (ABA PRODUÇÃO)
# ============================================================
def render_tab_production(prod_data: dict | None, prod_error: str | None, prod_source: str) -> None:
    """
    Aba da produção:
    - gráfico de barras Objetivo x Produção (hora a hora)
    - filtro visual do período (06:00-23:00)
    - tabela por hora
    - totais por turno
    """
    st.subheader("Producao horaria")
    st.caption(f"Fonte atual dos dados: {prod_source}")

    if not SYSTEM_CONFIG.production.enabled:
        st.info("A captura de produção está desabilitada na configuração atual.")
        return

    if prod_data is None:
        st.error(f"Falha ao ler DB1510: {prod_error or 'Erro desconhecido'}")
        return

    # Dados brutos
    hourly = prod_data["hourly"]      # 24 posições (0..23)
    totals = prod_data["totals"]      # {"t1", "t2", "t3"}

    # ----------------------------
    # Controles visuais da aba
    # ----------------------------
    col_cfg1, col_cfg2 = st.columns(2)

    meta_por_hora = col_cfg1.number_input(
        "Meta por hora",
        min_value=0,
        max_value=100000,
        value=35,
        step=1,
    )

    mostrar_periodo_produtivo = col_cfg2.checkbox(
        "Mostrar somente 06:00-23:00",
        value=True,
    )

    # ----------------------------
    # Monta DataFrame base
    # ----------------------------
    df_prod = pd.DataFrame(
        {
            "hora": list(range(24)),
            "producao": hourly,
        }
    )

    if mostrar_periodo_produtivo:
        df_prod = df_prod[(df_prod["hora"] >= 6) & (df_prod["hora"] <= 23)].copy()

    df_prod["hora_label"] = df_prod["hora"].apply(lambda h: f"{h:02d}:00")
    df_prod["objetivo"] = int(meta_por_hora)

    # Ordem fixa do eixo X
    order_horas = df_prod["hora_label"].tolist()

    # Formato longo para barras agrupadas
    df_plot = df_prod[["hora_label", "objetivo", "producao"]].rename(
        columns={"objetivo": "Objetivo", "producao": "Producao"}
    )
    df_long = df_plot.melt(
        id_vars=["hora_label"],
        value_vars=["Objetivo", "Producao"],
        var_name="serie",
        value_name="valor",
    )

    # ----------------------------
    # Métricas de topo
    # ----------------------------
    total_periodo = int(df_prod["producao"].sum())
    total_meta_periodo = int(df_prod["objetivo"].sum())

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Meta periodo", total_meta_periodo)
    m2.metric("Produzido periodo", total_periodo)
    m3.metric("Total T1", int(totals["t1"]))
    m4.metric("Total T2 / T3", f"{int(totals['t2'])} / {int(totals['t3'])}")

    # ----------------------------
    # Gráfico de barras estilo painel
    # ----------------------------
    chart = (
        alt.Chart(df_long)
        .mark_bar()
        .encode(
            x=alt.X(
                "hora_label:N",
                sort=order_horas,
                title="Hora",
                axis=alt.Axis(labelAngle=0),
            ),
            y=alt.Y("valor:Q", title="Pecas"),
            xOffset=alt.XOffset("serie:N"),
            color=alt.Color(
                "serie:N",
                scale=alt.Scale(
                    domain=["Objetivo", "Producao"],
                    range=["#1f5cff", "#f39c12"],
                ),
                legend=alt.Legend(title=""),
            ),
            tooltip=[
                alt.Tooltip("hora_label:N", title="Hora"),
                alt.Tooltip("serie:N", title="Serie"),
                alt.Tooltip("valor:Q", title="Valor"),
            ],
        )
        .properties(height=380)
    )

    st.altair_chart(chart, use_container_width=True)

    # ----------------------------
    # Tabela por hora
    # ----------------------------
    st.subheader("Tabela por hora")
    tabela = df_prod[["hora_label", "objetivo", "producao"]].rename(
        columns={
            "hora_label": "Hora",
            "objetivo": "Objetivo",
            "producao": "Producao",
        }
    )
    st.dataframe(tabela, width="stretch", hide_index=True)

    # ----------------------------
    # Totais por turno
    # ----------------------------
    st.subheader("Totais por turno")
    df_turnos = pd.DataFrame(
        [
            {"Turno": "T1", "Total": int(totals["t1"])},
            {"Turno": "T2", "Total": int(totals["t2"])},
            {"Turno": "T3", "Total": int(totals["t3"])},
        ]
    )
    st.dataframe(df_turnos, width="stretch", hide_index=True)


def stop_background_services(
    cam_listener: TriggerListener | None,
    prod_listener: ProductionTriggerListener | None,
) -> None:
    """Interrompe os listeners ativos antes de reaplicar a configuração."""

    for listener in (cam_listener, prod_listener):
        if listener is None:
            continue
        try:
            listener.stop()
        except Exception:
            pass


def test_plc_connection(config: SystemConfig) -> tuple[bool, str]:
    """Testa a conexão TCP/IP com o PLC configurado."""

    try:
        import snap7

        client = snap7.client.Client()
        client.connect(config.plc.ip, config.plc.rack, config.plc.slot)
        connected = bool(client.get_connected())
        try:
            if connected:
                client.disconnect()
        except Exception:
            pass
        if connected:
            return True, "Conexão com o PLC estabelecida com sucesso."
        return False, "A conexão foi iniciada, mas o cliente não confirmou estado conectado."
    except Exception as exc:
        return False, str(exc)




def render_tab_alarms() -> None:
    """Renderiza aba de alarmes a partir do SQL Server."""
    st.subheader("Alarmes")

    if not SYSTEM_CONFIG.database.enabled:
        st.info("Integração com banco desabilitada na configuração.")
        return

    repo = get_alarms_repository()
    if repo is None:
        st.info("Repositório de alarmes indisponível.")
        return

    try:
        active = repo.list_active_alarms(limit=100)
        history = repo.list_alarm_history(limit=200)
    except Exception as exc:
        st.error(f"Falha ao consultar alarmes no banco: {exc}")
        return

    c1, c2, c3 = st.columns(3)
    c1.metric("Alarmes ativos", len(active))
    c2.metric("Histórico carregado", len(history))
    c3.metric("Fonte", "SQL Server")

    st.markdown("### Ativos agora")
    if active:
        df_active = pd.DataFrame(active)
        preferred_cols = [
            col for col in [
                "LastEventUtc",
                "AlarmGroup",
                "AlarmIndex",
                "EventText",
                "AlarmClassName",
                "LastNotificationReasonText",
                "OccurrenceCount",
            ] if col in df_active.columns
        ]
        st.dataframe(df_active[preferred_cols] if preferred_cols else df_active, width="stretch", hide_index=True)
    else:
        st.success("Nenhum alarme ativo no momento.")

    st.markdown("### Histórico recente")
    if history:
        df_hist = pd.DataFrame(history)
        preferred_cols = [
            col for col in [
                "EventUtcDt",
                "AlarmGroup",
                "AlarmIndex",
                "NotificationReasonText",
                "EventText",
                "AlarmClassName",
                "StateText",
            ] if col in df_hist.columns
        ]
        st.dataframe(df_hist[preferred_cols] if preferred_cols else df_hist, width="stretch", hide_index=True)
    else:
        st.info("Sem histórico de alarmes para exibir.")


def render_tab_config(
    cam_listener: TriggerListener,
    prod_listener: ProductionTriggerListener,
) -> None:
    """Tela administrativa para editar e persistir a configuração central."""

    st.subheader("Configuração do sistema")
    st.caption(
        "Os campos abaixo editam o arquivo central de configuração. Ao salvar, "
        "os listeners são reiniciados para aplicar a nova parametrização."
    )

    saved_message = st.session_state.pop("config_saved_message", None)
    if saved_message:
        st.success(saved_message)

    st.info(f"Arquivo ativo: {SYSTEM_CONFIG.config_path}")

    action_col1, action_col2 = st.columns([1, 1])
    if action_col1.button("Testar conexão PLC", key="test_plc_connection_btn"):
        ok, message = test_plc_connection(SYSTEM_CONFIG)
        if ok:
            st.success(message)
        else:
            st.error(f"Falha no teste de conexão: {message}")

    raw_export = system_config_to_dict(SYSTEM_CONFIG)
    action_col2.download_button(
        label="Baixar configuração atual",
        data=json.dumps(raw_export, ensure_ascii=False, indent=2),
        file_name="cameras.json",
        mime="application/json",
    )

    current_raw = system_config_to_dict(SYSTEM_CONFIG)
    cameras = current_raw["cameras"]
    camera_ids = [camera["id"] for camera in cameras] or [""]

    with st.form("system_config_form"):
        st.markdown("### PLC")
        plc_col1, plc_col2, plc_col3 = st.columns(3)
        plc_ip = plc_col1.text_input("IP do PLC", value=current_raw["plc"]["ip"])
        plc_rack = plc_col2.number_input(
            "Rack",
            min_value=0,
            max_value=255,
            value=int(current_raw["plc"].get("rack", 0)),
            step=1,
        )
        plc_slot = plc_col3.number_input(
            "Slot",
            min_value=0,
            max_value=255,
            value=int(current_raw["plc"].get("slot", 1)),
            step=1,
        )

        st.markdown("### Runtime")
        run_col1, run_col2, run_col3 = st.columns(3)
        active_camera_id = run_col1.selectbox(
            "Câmera ativa",
            options=camera_ids,
            index=camera_ids.index(current_raw["runtime"].get("active_camera_id") or camera_ids[0]),
        )
        poll_ms = run_col2.number_input(
            "Poll do listener (ms)",
            min_value=20,
            max_value=10000,
            value=int(current_raw["runtime"].get("poll_ms", 100)),
            step=10,
        )
        heartbeat_s = run_col3.number_input(
            "Heartbeat da aplicação (s)",
            min_value=0.2,
            max_value=60.0,
            value=float(current_raw["runtime"].get("heartbeat_s", 1.0)),
            step=0.1,
            format="%.1f",
        )

        run_col4, run_col5 = st.columns(2)
        data_dir = run_col4.text_input("Pasta de dados", value=current_raw["runtime"].get("data_dir", "data"))
        reports_dir = run_col5.text_input(
            "Pasta de relatórios",
            value=current_raw["runtime"].get("reports_dir", "reports"),
        )

        st.markdown("### Câmeras")
        updated_cameras: list[dict[str, object]] = []
        for index, camera in enumerate(cameras):
            with st.expander(f"Câmera {index + 1} - {camera['id']}", expanded=(index == 0)):
                cam_col1, cam_col2 = st.columns([2, 1])
                cam_id = cam_col1.text_input(
                    "Identificador da câmera",
                    value=str(camera["id"]),
                    key=f"cam_id_{index}",
                ).strip()
                cam_enabled = cam_col2.checkbox(
                    "Habilitada",
                    value=bool(camera.get("enabled", True)),
                    key=f"cam_enabled_{index}",
                )

                st.markdown("**Histórico**")
                hist_col1, hist_col2, hist_col3 = st.columns(3)
                history_db = hist_col1.number_input(
                    "DB histórico",
                    min_value=1,
                    max_value=65535,
                    value=int(camera["history"]["db_number"]),
                    step=1,
                    key=f"cam_hist_db_{index}",
                )
                history_start = hist_col2.number_input(
                    "Offset histórico",
                    min_value=0,
                    max_value=2_000_000,
                    value=int(camera["history"]["db_start"]),
                    step=1,
                    key=f"cam_hist_start_{index}",
                )
                max_records = hist_col3.number_input(
                    "Máx. registros",
                    min_value=1,
                    max_value=100000,
                    value=int(camera["history"].get("max_records", 100)),
                    step=1,
                    key=f"cam_hist_max_{index}",
                )

                st.markdown("**Handshake da câmera**")
                hs_row1 = st.columns(3)
                hs_db = hs_row1[0].number_input(
                    "DB handshake",
                    min_value=1,
                    max_value=65535,
                    value=int(camera["handshake"]["db_number"]),
                    step=1,
                    key=f"cam_hs_db_{index}",
                )
                hs_start = hs_row1[1].number_input(
                    "Offset handshake",
                    min_value=0,
                    max_value=2_000_000,
                    value=int(camera["handshake"]["db_start"]),
                    step=1,
                    key=f"cam_hs_start_{index}",
                )
                hs_total = hs_row1[2].number_input(
                    "Tamanho handshake (bytes)",
                    min_value=16,
                    max_value=4096,
                    value=int(camera["handshake"].get("total_size", 16)),
                    step=4,
                    key=f"cam_hs_total_{index}",
                )

                hs_row2 = st.columns(4)
                hs_new_seq = hs_row2[0].number_input(
                    "ofs_new_seq",
                    min_value=0,
                    max_value=4096,
                    value=int(camera["handshake"].get("ofs_new_seq", 0)),
                    step=1,
                    key=f"cam_hs_new_{index}",
                )
                hs_plc_hb = hs_row2[1].number_input(
                    "ofs_plc_hb",
                    min_value=0,
                    max_value=4096,
                    value=int(camera["handshake"].get("ofs_plc_hb", 4)),
                    step=1,
                    key=f"cam_hs_plc_{index}",
                )
                hs_app_ack = hs_row2[2].number_input(
                    "ofs_app_ack",
                    min_value=0,
                    max_value=4096,
                    value=int(camera["handshake"].get("ofs_app_ack", 8)),
                    step=1,
                    key=f"cam_hs_ack_{index}",
                )
                hs_app_hb = hs_row2[3].number_input(
                    "ofs_app_hb",
                    min_value=0,
                    max_value=4096,
                    value=int(camera["handshake"].get("ofs_app_hb", 12)),
                    step=1,
                    key=f"cam_hs_apphb_{index}",
                )

                updated_cameras.append(
                    {
                        "id": cam_id,
                        "enabled": bool(cam_enabled),
                        "history": {
                            "db_number": int(history_db),
                            "db_start": int(history_start),
                            "max_records": int(max_records),
                        },
                        "handshake": {
                            "db_number": int(hs_db),
                            "db_start": int(hs_start),
                            "ofs_new_seq": int(hs_new_seq),
                            "ofs_plc_hb": int(hs_plc_hb),
                            "ofs_app_ack": int(hs_app_ack),
                            "ofs_app_hb": int(hs_app_hb),
                            "total_size": int(hs_total),
                        },
                    }
                )

        st.markdown("### Produção")
        prod_enabled = st.checkbox(
            "Habilitar captura de produção",
            value=bool(current_raw["production"].get("enabled", True)),
        )

        st.markdown("**Handshake da produção**")
        prod_hs = current_raw["production"]["handshake"]
        prod_hs_row1 = st.columns(3)
        prod_hs_db = prod_hs_row1[0].number_input(
            "DB handshake produção",
            min_value=1,
            max_value=65535,
            value=int(prod_hs["db_number"]),
            step=1,
        )
        prod_hs_start = prod_hs_row1[1].number_input(
            "Offset handshake produção",
            min_value=0,
            max_value=2_000_000,
            value=int(prod_hs["db_start"]),
            step=1,
        )
        prod_hs_total = prod_hs_row1[2].number_input(
            "Tamanho handshake produção",
            min_value=16,
            max_value=4096,
            value=int(prod_hs.get("total_size", 16)),
            step=4,
        )

        prod_hs_row2 = st.columns(4)
        prod_hs_new = prod_hs_row2[0].number_input("ofs_new_seq prod", min_value=0, max_value=4096, value=int(prod_hs.get("ofs_new_seq", 0)), step=1)
        prod_hs_plc = prod_hs_row2[1].number_input("ofs_plc_hb prod", min_value=0, max_value=4096, value=int(prod_hs.get("ofs_plc_hb", 4)), step=1)
        prod_hs_ack = prod_hs_row2[2].number_input("ofs_app_ack prod", min_value=0, max_value=4096, value=int(prod_hs.get("ofs_app_ack", 8)), step=1)
        prod_hs_apphb = prod_hs_row2[3].number_input("ofs_app_hb prod", min_value=0, max_value=4096, value=int(prod_hs.get("ofs_app_hb", 12)), step=1)

        st.markdown("**Layout dos dados de produção**")
        prod_layout = current_raw["production"]["layout"]
        prod_row1 = st.columns(3)
        prod_db = prod_row1[0].number_input("DB produção", min_value=1, max_value=65535, value=int(prod_layout["db_number"]), step=1)
        prod_start = prod_row1[1].number_input("Offset base produção", min_value=0, max_value=2_000_000, value=int(prod_layout["db_start"]), step=1)
        prod_read_size = prod_row1[2].number_input("Tamanho leitura produção", min_value=1, max_value=4096, value=int(prod_layout["read_size"]), step=1)

        prod_row2 = st.columns(4)
        prod_hourly_start = prod_row2[0].number_input("hourly_start", min_value=0, max_value=4096, value=int(prod_layout.get("hourly_start", 0)), step=1)
        prod_hourly_count = prod_row2[1].number_input("hourly_count", min_value=1, max_value=2000, value=int(prod_layout.get("hourly_count", 24)), step=1)
        prod_t1 = prod_row2[2].number_input("total_t1_ofs", min_value=0, max_value=4096, value=int(prod_layout.get("total_t1_ofs", 48)), step=1)
        prod_t2 = prod_row2[3].number_input("total_t2_ofs", min_value=0, max_value=4096, value=int(prod_layout.get("total_t2_ofs", 50)), step=1)

        prod_row3 = st.columns(1)
        prod_t3 = prod_row3[0].number_input("total_t3_ofs", min_value=0, max_value=4096, value=int(prod_layout.get("total_t3_ofs", 52)), step=1)

        st.markdown("### Banco de dados")
        db_cfg = current_raw.get("database", {})
        db_row1 = st.columns(2)
        db_enabled = db_row1[0].checkbox("Habilitar SQL Server", value=bool(db_cfg.get("enabled", False)))
        db_trust = db_row1[1].checkbox("TrustServerCertificate", value=bool(db_cfg.get("trust_server_certificate", True)))

        db_row2 = st.columns(2)
        db_server = db_row2[0].text_input("Servidor SQL", value=str(db_cfg.get("server", "localhost,1433")))
        db_name = db_row2[1].text_input("Banco SQL", value=str(db_cfg.get("database", "UCP")))

        db_row3 = st.columns(2)
        db_user = db_row3[0].text_input("Usuário SQL", value=str(db_cfg.get("username", "")))
        db_password = db_row3[1].text_input("Senha SQL", value=str(db_cfg.get("password", "")), type="password")

        db_row4 = st.columns(3)
        db_machine_code = db_row4[0].text_input("MachineCode", value=str(db_cfg.get("machine_code", "HENN_PINTURA_PU")))
        db_snapshot_interval = db_row4[1].number_input("Intervalo snapshot (s)", min_value=1, max_value=3600, value=int(db_cfg.get("snapshot_interval_s", 30)), step=1)
        db_timeout = db_row4[2].number_input("Timeout SQL (s)", min_value=1, max_value=60, value=int(db_cfg.get("timeout_s", 5)), step=1)

        submitted = st.form_submit_button("Salvar configuração e reaplicar", type="primary")

        if submitted:
            updated_raw = {
                "plc": {
                    "ip": plc_ip.strip(),
                    "rack": int(plc_rack),
                    "slot": int(plc_slot),
                },
                "runtime": {
                    "active_camera_id": active_camera_id,
                    "data_dir": data_dir.strip(),
                    "reports_dir": reports_dir.strip(),
                    "poll_ms": int(poll_ms),
                    "heartbeat_s": float(heartbeat_s),
                },
                "production": {
                    "enabled": bool(prod_enabled),
                    "handshake": {
                        "db_number": int(prod_hs_db),
                        "db_start": int(prod_hs_start),
                        "ofs_new_seq": int(prod_hs_new),
                        "ofs_plc_hb": int(prod_hs_plc),
                        "ofs_app_ack": int(prod_hs_ack),
                        "ofs_app_hb": int(prod_hs_apphb),
                        "total_size": int(prod_hs_total),
                    },
                    "layout": {
                        "db_number": int(prod_db),
                        "db_start": int(prod_start),
                        "hourly_start": int(prod_hourly_start),
                        "hourly_count": int(prod_hourly_count),
                        "total_t1_ofs": int(prod_t1),
                        "total_t2_ofs": int(prod_t2),
                        "total_t3_ofs": int(prod_t3),
                        "read_size": int(prod_read_size),
                    },
                },
                "database": {
                    "enabled": bool(db_enabled),
                    "server": db_server.strip(),
                    "database": db_name.strip(),
                    "username": db_user.strip(),
                    "password": db_password,
                    "trust_server_certificate": bool(db_trust),
                    "machine_code": db_machine_code.strip(),
                    "snapshot_interval_s": int(db_snapshot_interval),
                    "timeout_s": int(db_timeout),
                },
                "cameras": updated_cameras,
            }

            try:
                validated_config = build_system_config(updated_raw, config_path=SYSTEM_CONFIG.config_path)
                save_system_config(validated_config, SYSTEM_CONFIG.config_path)
                stop_background_services(cam_listener, prod_listener)
                st.cache_resource.clear()
                st.session_state["config_saved_message"] = (
                    "Configuração salva com sucesso. Os serviços foram reiniciados "
                    "com os novos parâmetros."
                )
                st.rerun()
            except ConfigError as exc:
                st.error(f"Configuração inválida: {exc}")
            except Exception as exc:
                st.error(f"Falha ao salvar a configuração: {exc}")

    with st.expander("Visualizar JSON atual", expanded=False):
        st.code(
            json.dumps(system_config_to_dict(SYSTEM_CONFIG), ensure_ascii=False, indent=2),
            language="json",
        )


# ============================================================
# MAIN - INICIALIZAÇÃO DOS SERVIÇOS
# ============================================================
st.sidebar.header("Controles")

# Listener da câmera
trigger_listener = get_trigger_listener()
if not trigger_listener.is_running:
    trigger_listener.start_background()

# Listener da produção
prod_trigger_listener = get_production_trigger_listener()
if SYSTEM_CONFIG.production.enabled and not prod_trigger_listener.is_running:
    prod_trigger_listener.start_background()

# Sidebar: status + ações
render_sidebar_services(trigger_listener, prod_trigger_listener)
render_sidebar_actions()


# ============================================================
# MAIN - CARREGAMENTO DE DADOS
# ============================================================
df_cam = load_today_camera_df()
prod_data, prod_error, prod_source = resolve_production_snapshot(prod_trigger_listener)


# ============================================================
# MAIN - LAYOUT PRINCIPAL
# ============================================================
st.title(f"VS Cam Dashboard - {ACTIVE_CAMERA.id}")

tab_cam, tab_prod, tab_alarms, tab_cfg = st.tabs([
    f"Camera ({ACTIVE_CAMERA.id})",
    "Producao",
    "Alarmes",
    "Configuração",
])

with tab_cam:
    render_tab_camera(df_cam)

with tab_prod:
    render_tab_production(prod_data, prod_error, prod_source)

with tab_alarms:
    render_tab_alarms()

with tab_cfg:
    render_tab_config(trigger_listener, prod_trigger_listener)
