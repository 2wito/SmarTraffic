"""Storage of the green lights."""

from collections.abc import Sequence
from datetime import datetime

from smart_traffic.domain.identifiers import JunctionId, PhaseId
from smart_traffic.domain.junction_signal import GreenPeriod, SignalMode
from smart_traffic.domain.signal import LONGEST_CYCLE
from smart_traffic.infrastructure.sql.database import Database, Row
from smart_traffic.infrastructure.sql.time_conversion import (
    from_microseconds,
    to_microseconds,
)


class SqlGreenPeriodRepository:
    """Keeps every green light. The latest one tells the current state."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def save(self, period: GreenPeriod) -> None:
        """Store a green light, or its new end if it was already stored."""
        self._database.execute(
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
        row = self._database.execute(
            """
            SELECT * FROM green_periods WHERE junction_id = ?
            ORDER BY green_period_id DESC LIMIT 1
            """,
            (junction_id,),
        ).fetchone()
        return None if row is None else _to_period(row)

    def list_between(
        self, junction_id: JunctionId, start: datetime, end: datetime
    ) -> Sequence[GreenPeriod]:
        """Return the lights that were green between the times, oldest first."""
        rows = self._database.execute(
            """
            SELECT * FROM green_periods
            WHERE junction_id = ? AND started_at_us < ? AND ends_at_us > ?
                AND started_at_us > ?
            ORDER BY started_at_us
            """,
            (
                junction_id,
                to_microseconds(end),
                to_microseconds(start),
                # Lets the index skip old lights. No green lasts this long.
                to_microseconds(start - 2 * LONGEST_CYCLE),
            ),
        )
        return [_to_period(row) for row in rows]


def _to_period(row: Row) -> GreenPeriod:
    return GreenPeriod(
        junction_id=JunctionId(row["junction_id"]),
        phase_id=PhaseId(row["phase_id"]),
        started_at=from_microseconds(row["started_at_us"]),
        ends_at=from_microseconds(row["ends_at_us"]),
        mode=SignalMode(row["mode"]),
    )
