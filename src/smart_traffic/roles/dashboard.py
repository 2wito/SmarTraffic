"""The system as the dashboard sees it when the services run separately."""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Final

from smart_traffic.api.system import LiveSettings, SystemUnavailableError
from smart_traffic.application.city import CityPart, CityState
from smart_traffic.application.errors import UnknownJunctionError
from smart_traffic.application.overview import JunctionStatus
from smart_traffic.application.ports import Clock
from smart_traffic.bootstrap import build_overview
from smart_traffic.domain.errors import UnknownMovementError
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.infrastructure.postgres.city_repository import (
    CityNotPreparedError,
    CityRepository,
)
from smart_traffic.infrastructure.postgres.database import (
    DATABASE_FAILURES,
    PostgresDatabase,
    PostgresPool,
)
from smart_traffic.infrastructure.sql.junction_repository import SqlJunctionRepository
from smart_traffic.roles.clock import CityClock

LONGEST_SILENCE: Final = timedelta(seconds=10)
ANSWER_SECONDS: Final = 3.0
ASK_AGAIN_SECONDS: Final = 0.05


class RemoteCity:
    """Reads everything from the database, so any number may work side by side."""

    def __init__(self, pool: PostgresPool, real_clock: Clock) -> None:
        self._pool = pool
        self._real_clock = real_clock

    def real_now(self) -> datetime:
        """Return the real time."""
        return self._real_clock.now()

    def simulated_now(self) -> datetime:
        """Return the time in the city."""
        return self._read_state().now(self._real_clock.now())

    def list_stopped_parts(self) -> list[CityPart]:
        """Return the services that gave no sign of life for a while."""
        with self._database() as database:
            return CityRepository(database).list_stopped_parts(LONGEST_SILENCE)

    def read_overview(self) -> list[JunctionStatus]:
        """Return the state of all junctions at one consistent moment."""
        with self._database() as database, database.read_snapshot():
            clock = CityClock(self._real_clock, CityRepository(database).read())
            return build_overview(database, clock).get()

    def get_settings(self) -> LiveSettings:
        """Return the current settings."""
        state = self._read_state()
        return LiveSettings(state.speed, state.smart_lights, state.green_wave)

    def change_settings(self, settings: LiveSettings) -> None:
        """Replace the settings."""
        with self._database() as database:
            CityRepository(database).update(
                lambda state: state.with_settings(
                    self._real_clock.now(),
                    speed=settings.speed,
                    smart_lights=settings.smart_lights,
                    green_wave=settings.green_wave,
                )
            )

    def change_queue(self, junction_id: JunctionId, movement_id: MovementId, change: int) -> int:
        """Ask the connector for a change and wait for its answer."""
        with self._database() as database:
            try:
                SqlJunctionRepository(database).get(junction_id).get_movement(movement_id)
            except (UnknownJunctionError, UnknownMovementError) as error:
                raise LookupError(movement_id) from error
            city = CityRepository(database)
            change_id = city.request_queue_change(junction_id, movement_id, change)
            deadline = time.monotonic() + ANSWER_SECONDS
            while time.monotonic() < deadline:
                answer = city.take_answer(change_id)
                if answer is not None:
                    return answer
                time.sleep(ASK_AGAIN_SECONDS)
            answer = city.withdraw_queue_change(change_id)
            if answer is None:
                raise SystemUnavailableError("the connector does not answer")
            return answer

    def _read_state(self) -> CityState:
        with self._database() as database:
            return CityRepository(database).read()

    @contextmanager
    def _database(self) -> Iterator[PostgresDatabase]:
        try:
            with self._pool.database() as database:
                yield database
        except (*DATABASE_FAILURES, CityNotPreparedError) as error:
            raise SystemUnavailableError(str(error)) from error
