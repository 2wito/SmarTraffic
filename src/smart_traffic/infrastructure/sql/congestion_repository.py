"""Storage of the analysis results."""

from smart_traffic.domain.congestion import (
    JunctionCongestion,
    MovementCongestion,
    TrafficMeasurement,
)
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.time_conversion import (
    MICROSECOND,
    from_microseconds,
    to_microseconds,
)


class SqlCongestionRepository:
    """Stores a snapshot of a junction and its movements for every analysis."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def add(self, congestion: JunctionCongestion) -> None:
        """Store one result of the analysis."""
        with self._database.transaction():
            inserted = self._database.execute(
                """
                INSERT INTO congestion_snapshots (junction_id, measured_at_us, load)
                VALUES (?, ?, ?)
                RETURNING snapshot_id
                """,
                (
                    congestion.junction_id,
                    to_microseconds(congestion.measured_at),
                    congestion.load,
                ),
            ).fetchone()
            assert inserted is not None
            self._database.execute_many(
                """
                INSERT INTO movement_snapshots (
                    snapshot_id, position, movement_id, queue_length,
                    longest_wait_us, flow_per_minute, load
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        inserted["snapshot_id"],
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
        row = self._database.execute(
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
        rows = self._database.execute(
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
