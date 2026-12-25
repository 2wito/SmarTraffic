"""Storage of alerts."""

from collections.abc import Sequence
from datetime import datetime

from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.time_conversion import (
    from_microseconds,
    to_microseconds,
)


class SqlAlertRepository:
    """Keeps resolved alerts as history beside the active ones."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def open(self, alert: Alert) -> None:
        """Store an active alert. Ignored if the movement already has one."""
        self._database.execute(
            """
            INSERT INTO alerts (junction_id, movement_id, kind, started_at_us, detected_at_us)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (junction_id, movement_id) WHERE resolved_at_us IS NULL DO NOTHING
            """,
            (
                alert.junction_id,
                alert.movement_id,
                alert.kind,
                to_microseconds(alert.started_at),
                to_microseconds(alert.detected_at),
            ),
        )

    def resolve(self, alert: Alert, resolved_at: datetime) -> None:
        """Mark an active alert as over. Ignored if it is not active."""
        self._database.execute(
            """
            UPDATE alerts SET resolved_at_us = ?
            WHERE junction_id = ? AND movement_id = ? AND kind = ? AND started_at_us = ?
                AND resolved_at_us IS NULL
            """,
            (
                to_microseconds(resolved_at),
                alert.junction_id,
                alert.movement_id,
                alert.kind,
                to_microseconds(alert.started_at),
            ),
        )

    def list_active(self, junction_id: JunctionId) -> Sequence[Alert]:
        """Return the active alerts of the junction, longest running first."""
        rows = self._database.execute(
            """
            SELECT * FROM alerts
            WHERE junction_id = ? AND resolved_at_us IS NULL
            ORDER BY started_at_us, alert_id
            """,
            (junction_id,),
        )
        return [
            Alert(
                junction_id=junction_id,
                movement_id=MovementId(row["movement_id"]),
                kind=AlertKind(row["kind"]),
                started_at=from_microseconds(row["started_at_us"]),
                detected_at=from_microseconds(row["detected_at_us"]),
            )
            for row in rows
        ]

    def count(self) -> int:
        """Return how many alerts were ever raised, in all junctions."""
        row = self._database.execute("SELECT count(*) AS alerts FROM alerts").fetchone()
        return 0 if row is None else int(row["alerts"])
