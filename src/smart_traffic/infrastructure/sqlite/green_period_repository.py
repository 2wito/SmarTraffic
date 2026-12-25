"""SQLite storage of the green lights."""

import sqlite3

from smart_traffic.domain.identifiers import JunctionId, PhaseId
from smart_traffic.domain.junction_signal import GreenPeriod, SignalMode
from smart_traffic.infrastructure.sqlite.time_conversion import (
    from_microseconds,
    to_microseconds,
)


class SqliteGreenPeriodRepository:
    """Keeps every green light. The latest one tells the current state."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def save(self, period: GreenPeriod) -> None:
        """Store a green light, or its new end if it was already stored."""
        self._connection.execute(
            """
            INSERT INTO green_periods (junction_id, started_at_us, ends_at_us, phase_id, mode)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (junction_id, started_at_us) DO UPDATE
            SET ends_at_us = excluded.ends_at_us, mode = excluded.mode
            """,
            (
                period.junction_id,
                to_microseconds(period.started_at),
                to_microseconds(period.ends_at),
                period.phase_id,
                period.mode,
            ),
        )

    def get_latest(self, junction_id: JunctionId) -> GreenPeriod | None:
        """Return the light that was stored last, or ``None`` before the first."""
        row = self._connection.execute(
            """
            SELECT * FROM green_periods WHERE junction_id = ?
            ORDER BY green_period_id DESC LIMIT 1
            """,
            (junction_id,),
        ).fetchone()
        if row is None:
            return None
        return GreenPeriod(
            junction_id=junction_id,
            phase_id=PhaseId(row["phase_id"]),
            started_at=from_microseconds(row["started_at_us"]),
            ends_at=from_microseconds(row["ends_at_us"]),
            mode=SignalMode(row["mode"]),
        )
