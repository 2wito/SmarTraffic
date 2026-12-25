"""SQLite storage of sensor events."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.infrastructure.sqlite.time_conversion import (
    from_microseconds,
    to_microseconds,
)


class SqliteSensorEventRepository:
    """Append-only event storage that recognises repeated deliveries."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def add(self, event: SensorEvent) -> bool:
        """Store the event and return whether it was new."""
        cursor = self._connection.execute(
            """
            INSERT INTO sensor_events (
                junction_id, event_id, movement_id, event_type, occurred_at_us
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (junction_id, event_id) DO NOTHING
            """,
            (
                event.junction_id,
                event.event_id,
                event.movement_id,
                event.event_type,
                to_microseconds(event.occurred_at),
            ),
        )
        return cursor.rowcount == 1

    def list_between(
        self,
        junction_id: JunctionId,
        start: datetime,
        end: datetime,
        only: SensorEventType | None = None,
    ) -> Sequence[SensorEvent]:
        """Return the events with ``start <= occurred_at < end``, oldest first.

        Events with the same time keep the order in which they were received.
        """
        rows = self._connection.execute(
            """
            SELECT * FROM sensor_events
            WHERE junction_id = ? AND occurred_at_us >= ? AND occurred_at_us < ?
                AND (? IS NULL OR event_type = ?)
            ORDER BY occurred_at_us, sequence
            """,
            (junction_id, to_microseconds(start), to_microseconds(end), only, only),
        )
        return [_to_event(row) for row in rows]

    def get_latest_time(self, junction_id: JunctionId) -> datetime | None:
        """Return when the newest event occurred, or ``None`` if there is none."""
        latest: int | None = self._connection.execute(
            "SELECT max(occurred_at_us) FROM sensor_events WHERE junction_id = ?", (junction_id,)
        ).fetchone()[0]
        return None if latest is None else from_microseconds(latest)


def _to_event(row: sqlite3.Row) -> SensorEvent:
    return SensorEvent(
        event_id=EventId(row["event_id"]),
        junction_id=JunctionId(row["junction_id"]),
        movement_id=MovementId(row["movement_id"]),
        event_type=SensorEventType(row["event_type"]),
        occurred_at=from_microseconds(row["occurred_at_us"]),
    )
