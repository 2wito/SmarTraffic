"""Storage of junctions."""

from collections.abc import Sequence

from smart_traffic.application.errors import JunctionAlreadyExistsError, UnknownJunctionError
from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.signal import Phase, SignalTiming
from smart_traffic.infrastructure.sql.database import Database, Row
from smart_traffic.infrastructure.sql.time_conversion import MICROSECOND


class SqlJunctionRepository:
    """Stores each junction together with its movements and phases."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def add(self, junction: Junction) -> None:
        """Store a junction, or raise ``JunctionAlreadyExistsError``."""
        with self._database.transaction():
            self._insert_junction(junction)
            self._insert_movements(junction)
            self._insert_phases(junction)

    def get(self, junction_id: JunctionId) -> Junction:
        """Return the junction, or raise ``UnknownJunctionError``."""
        row = self._database.execute(
            "SELECT * FROM junctions WHERE junction_id = ?", (junction_id,)
        ).fetchone()
        if row is None:
            raise UnknownJunctionError(junction_id)
        return self._to_junction(row)

    def list_all(self) -> Sequence[Junction]:
        """Return every junction, in the order in which they were added."""
        rows = self._database.execute("SELECT * FROM junctions ORDER BY position")
        return [self._to_junction(row) for row in rows]

    def _insert_junction(self, junction: Junction) -> None:
        timing = junction.timing
        cursor = self._database.execute(
            """
            INSERT INTO junctions (
                junction_id, name, cycle_us, min_green_us,
                max_green_us, yellow_us, all_red_us, position
            )
            SELECT ?, ?, ?, ?, ?, ?, ?, coalesce(max(position), 0) + 1
            FROM junctions WHERE true
            ON CONFLICT (junction_id) DO NOTHING
            """,
            (
                junction.junction_id,
                junction.name,
                timing.cycle // MICROSECOND,
                timing.min_green // MICROSECOND,
                timing.max_green // MICROSECOND,
                timing.yellow // MICROSECOND,
                timing.all_red // MICROSECOND,
            ),
        )
        if cursor.rowcount == 0:
            raise JunctionAlreadyExistsError(junction.junction_id)

    def _insert_movements(self, junction: Junction) -> None:
        self._database.execute_many(
            """
            INSERT INTO movements (
                junction_id, movement_id, position, direction, turn,
                queue_capacity, max_flow_per_minute
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    junction.junction_id,
                    movement.movement_id,
                    position,
                    movement.direction,
                    movement.turn,
                    movement.queue_capacity,
                    movement.max_flow_per_minute,
                )
                for position, movement in enumerate(junction.movements)
            ],
        )

    def _insert_phases(self, junction: Junction) -> None:
        self._database.execute_many(
            "INSERT INTO phases (junction_id, phase_id, position) VALUES (?, ?, ?)",
            [
                (junction.junction_id, phase.phase_id, position)
                for position, phase in enumerate(junction.phases)
            ],
        )
        self._database.execute_many(
            "INSERT INTO phase_movements (junction_id, phase_id, movement_id) VALUES (?, ?, ?)",
            [
                (junction.junction_id, phase.phase_id, movement_id)
                for phase in junction.phases
                for movement_id in sorted(phase.movement_ids)
            ],
        )

    def _to_junction(self, row: Row) -> Junction:
        junction_id = JunctionId(row["junction_id"])
        return Junction(
            junction_id=junction_id,
            name=row["name"],
            movements=self._load_movements(junction_id),
            phases=self._load_phases(junction_id),
            timing=SignalTiming(
                cycle=row["cycle_us"] * MICROSECOND,
                min_green=row["min_green_us"] * MICROSECOND,
                max_green=row["max_green_us"] * MICROSECOND,
                yellow=row["yellow_us"] * MICROSECOND,
                all_red=row["all_red_us"] * MICROSECOND,
            ),
        )

    def _load_movements(self, junction_id: JunctionId) -> list[Movement]:
        rows = self._database.execute(
            "SELECT * FROM movements WHERE junction_id = ? ORDER BY position", (junction_id,)
        )
        return [
            Movement(
                movement_id=MovementId(row["movement_id"]),
                direction=Direction(row["direction"]),
                turn=Turn(row["turn"]),
                queue_capacity=row["queue_capacity"],
                max_flow_per_minute=row["max_flow_per_minute"],
            )
            for row in rows
        ]

    def _load_phases(self, junction_id: JunctionId) -> list[Phase]:
        rows = self._database.execute(
            """
            SELECT phase_id, movement_id
            FROM phases JOIN phase_movements USING (junction_id, phase_id)
            WHERE junction_id = ?
            ORDER BY position
            """,
            (junction_id,),
        )
        movement_ids: dict[PhaseId, list[MovementId]] = {}
        for row in rows:
            phase_id = PhaseId(row["phase_id"])
            movement_ids.setdefault(phase_id, []).append(MovementId(row["movement_id"]))
        return [Phase(phase_id, served) for phase_id, served in movement_ids.items()]
