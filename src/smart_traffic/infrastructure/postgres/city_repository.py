"""Storage of everything that the separate services share, except the traffic itself."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from smart_traffic.application.city import CityPart, CityState
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.infrastructure.sql.database import Database, Row
from smart_traffic.infrastructure.sql.time_conversion import from_microseconds, to_microseconds


class CityNotPreparedError(Exception):
    """The ``prepare`` command has not run on this database yet."""


@dataclass(frozen=True, slots=True)
class QueueChange:
    """A request to add vehicles to a lane, or to remove them if it is negative."""

    change_id: int
    junction_id: JunctionId
    movement_id: MovementId
    change: int


class CityRepository:
    """The single row of the city, requests to its connector, and signs of life."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def create(self, state: CityState) -> None:
        """Store the first state. Ignored if the city exists."""
        self._database.execute(
            """
            INSERT INTO city (
                city_id, real_us, simulated_us, reached_us, received_us,
                speed, smart_lights, green_wave
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (city_id) DO NOTHING
            """,
            (
                to_microseconds(state.real),
                to_microseconds(state.simulated),
                to_microseconds(state.reached),
                to_microseconds(state.received),
                state.speed,
                state.smart_lights,
                state.green_wave,
            ),
        )

    def read(self) -> CityState:
        """Return the state, or raise ``CityNotPreparedError``."""
        return _to_state(self._database.execute("SELECT * FROM city").fetchone())

    def update(self, change: Callable[[CityState], CityState]) -> CityState:
        """Replace the state. Changes at the same time are applied one after the other."""
        with self._database.transaction():
            row = self._database.execute("SELECT * FROM city FOR UPDATE").fetchone()
            state = change(_to_state(row))
            self._database.execute(
                """
                UPDATE city SET real_us = ?, simulated_us = ?, reached_us = ?,
                    received_us = ?, speed = ?, smart_lights = ?, green_wave = ?
                """,
                (
                    to_microseconds(state.real),
                    to_microseconds(state.simulated),
                    to_microseconds(state.reached),
                    to_microseconds(state.received),
                    state.speed,
                    state.smart_lights,
                    state.green_wave,
                ),
            )
        return state

    def report_reached(self, moment: datetime) -> None:
        """Tell the other services that all vehicles until this time were reported."""
        self._database.execute("UPDATE city SET reached_us = ?", (to_microseconds(moment),))

    def report_received(self, moment: datetime) -> None:
        """Tell the other services that all reports until this time were stored."""
        self._database.execute(
            "UPDATE city SET received_us = ? WHERE received_us < ?",
            (to_microseconds(moment), to_microseconds(moment)),
        )

    def request_queue_change(
        self, junction_id: JunctionId, movement_id: MovementId, change: int
    ) -> int:
        """Ask the connector for other vehicles and return the number of the request."""
        row = self._database.execute(
            """
            INSERT INTO queue_changes (junction_id, movement_id, change) VALUES (?, ?, ?)
            RETURNING change_id
            """,
            (junction_id, movement_id, change),
        ).fetchone()
        assert row is not None
        return int(row["change_id"])

    def list_queue_changes(self) -> Sequence[QueueChange]:
        """Return the requests that wait for an answer, oldest first."""
        rows = self._database.execute(
            "SELECT * FROM queue_changes WHERE changed IS NULL ORDER BY change_id"
        )
        return [
            QueueChange(
                row["change_id"],
                JunctionId(row["junction_id"]),
                MovementId(row["movement_id"]),
                row["change"],
            )
            for row in rows
        ]

    def answer_queue_change(self, change_id: int, changed: int) -> bool:
        """Store the change that was possible. Return whether anybody still waits for it."""
        result = self._database.execute(
            "UPDATE queue_changes SET changed = ? WHERE change_id = ?", (changed, change_id)
        )
        return result.rowcount == 1

    def take_answer(self, change_id: int) -> int | None:
        """Return the answer and forget the request, or return ``None`` if there is none."""
        row = self._database.execute(
            """
            DELETE FROM queue_changes WHERE change_id = ? AND changed IS NOT NULL
            RETURNING changed
            """,
            (change_id,),
        ).fetchone()
        return None if row is None else int(row["changed"])

    def withdraw_queue_change(self, change_id: int) -> int | None:
        """Forget a request. Return its answer if it was given in the last moment."""
        row = self._database.execute(
            "DELETE FROM queue_changes WHERE change_id = ? RETURNING changed", (change_id,)
        ).fetchone()
        return None if row is None else row["changed"]

    def beat(self, part: CityPart) -> None:
        """Report that a part works."""
        self._database.execute(
            """
            INSERT INTO heartbeats (part, seen_at) VALUES (?, now())
            ON CONFLICT (part) DO UPDATE SET seen_at = now()
            """,
            (part,),
        )

    def list_stopped_parts(self, silence: timedelta) -> list[CityPart]:
        """Return the parts that gave no sign of life for this long."""
        # The server compares its own times, so clocks that disagree do not matter.
        rows = self._database.execute(
            "SELECT part FROM heartbeats WHERE seen_at > now() - CAST(? AS INTERVAL)", (silence,)
        )
        alive = {row["part"] for row in rows}
        return [part for part in CityPart if part not in alive]

    def delete_history(self, before: datetime) -> None:
        """Delete traffic, measurements and lights that ended before the time."""
        limit = to_microseconds(before)
        junctions = "junction_id IN (SELECT junction_id FROM junctions)"
        with self._database.transaction():
            self._database.execute(
                f"""
                DELETE FROM movement_snapshots WHERE snapshot_id IN (
                    SELECT snapshot_id FROM congestion_snapshots
                    WHERE {junctions} AND measured_at_us < ?
                )
                """,
                (limit,),
            )
            for table, column in (
                ("congestion_snapshots", "measured_at_us"),
                ("sensor_events", "occurred_at_us"),
                ("green_periods", "started_at_us"),
            ):
                self._database.execute(
                    f"DELETE FROM {table} WHERE {junctions} AND {column} < ?", (limit,)
                )
            self._database.execute("DELETE FROM alerts WHERE resolved_at_us < ?", (limit,))


def _to_state(row: Row | None) -> CityState:
    if row is None:
        raise CityNotPreparedError
    return CityState(
        real=from_microseconds(row["real_us"]),
        simulated=from_microseconds(row["simulated_us"]),
        reached=from_microseconds(row["reached_us"]),
        received=from_microseconds(row["received_us"]),
        speed=row["speed"],
        smart_lights=row["smart_lights"],
        green_wave=row["green_wave"],
    )
