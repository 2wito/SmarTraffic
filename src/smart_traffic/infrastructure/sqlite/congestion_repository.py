"""SQLite storage of the analysis results."""

import sqlite3

from smart_traffic.domain.congestion import (
    JunctionCongestion,
    MovementCongestion,
    TrafficMeasurement,
)
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.infrastructure.sqlite.connection import transaction
from smart_traffic.infrastructure.sqlite.time_conversion import (
    MICROSECOND,
    from_microseconds,
    to_microseconds,
)


class SqliteCongestionRepository:
    """Stores a snapshot of a junction and its movements for every analysis."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def add(self, congestion: JunctionCongestion) -> None:
        """Store one result of the analysis."""
        with transaction(self._connection):
            cursor = self._connection.execute(
                """
                INSERT INTO congestion_snapshots (junction_id, measured_at_us, load)
                VALUES (?, ?, ?)
                """,
                (
                    congestion.junction_id,
                    to_microseconds(congestion.measured_at),
                    congestion.load,
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO movement_snapshots (
                    snapshot_id, position, movement_id, queue_length,
                    longest_wait_us, flow_per_minute, load
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        cursor.lastrowid,
                        position,
                        movement.movement_id,
                        movement.measurement.queue_length,
                        movement.measurement.longest_wait // MICROSECOND,
                        movement.measurement.flow_per_minute,
                        movement.load,
                    )
                    for position, movement in enumerate(congestion.movements)
                ],
            )

    def get_latest(self, junction_id: JunctionId) -> JunctionCongestion | None:
        """Return the most recent result, or ``None`` before the first analysis."""
        row = self._connection.execute(
            """
            SELECT * FROM congestion_snapshots
            WHERE junction_id = ?
            ORDER BY measured_at_us DESC, snapshot_id DESC
            LIMIT 1
            """,
            (junction_id,),
        ).fetchone()
        if row is None:
            return None
        return JunctionCongestion(
            junction_id=junction_id,
            measured_at=from_microseconds(row["measured_at_us"]),
            load=row["load"],
            movements=self._load_movements(row["snapshot_id"]),
        )

    def _load_movements(self, snapshot_id: int) -> tuple[MovementCongestion, ...]:
        rows = self._connection.execute(
            "SELECT * FROM movement_snapshots WHERE snapshot_id = ? ORDER BY position",
            (snapshot_id,),
        )
        return tuple(
            MovementCongestion(
                movement_id=MovementId(row["movement_id"]),
                measurement=TrafficMeasurement(
                    queue_length=row["queue_length"],
                    longest_wait=row["longest_wait_us"] * MICROSECOND,
                    flow_per_minute=row["flow_per_minute"],
                ),
                load=row["load"],
            )
            for row in rows
        )
