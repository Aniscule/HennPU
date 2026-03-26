from __future__ import annotations

"""Repositório de leitura de alarmes no SQL Server."""

from vscam.db.sql_server import SqlServerClient


class AlarmsRepository:
    """Consultas de alarmes consumidas pelo frontend."""

    def __init__(self, sql_client: SqlServerClient) -> None:
        self.sql = sql_client

    def list_active_alarms(self, limit: int = 100) -> list[dict]:
        return self.sql.fetch_all(
            "SELECT TOP (?) * FROM dbo.vw_ActiveAlarms ORDER BY LastEventUtc DESC;",
            [int(limit)],
        )

    def list_alarm_history(self, limit: int = 500) -> list[dict]:
        return self.sql.fetch_all(
            "SELECT TOP (?) * FROM dbo.vw_AlarmEventsNormalized ORDER BY DbId DESC;",
            [int(limit)],
        )
