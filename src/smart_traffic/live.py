"""A city that keeps running in the background while others look at it."""

import logging
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import TracebackType
from typing import Final, Self

from smart_traffic.api.system import LiveSettings
from smart_traffic.application.control import ControlPolicy
from smart_traffic.application.overview import JunctionStatus
from smart_traffic.application.ports import Clock
from smart_traffic.bootstrap import build_application, build_control, build_overview
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.maintenance import delete_everything
from smart_traffic.simulator.clock import SimulatedClock
from smart_traffic.simulator.runner import SimulationRunner
from smart_traffic.simulator.scenario import (
    ScenarioOptions,
    example_city,
    example_roads,
    simulate_example_city,
)
from smart_traffic.simulator.simulation import STEP

logger = logging.getLogger(__name__)

LONGEST_PAUSE_SECONDS: Final = 0.1


class DatabaseInUseError(Exception):
    """Another process already runs a city on this database."""


@dataclass(frozen=True, slots=True)
class _Pace:
    """A moment at which real and simulated time are known, and the speed since then."""

    real: datetime
    simulated: datetime
    speed: float

    def simulated_at(self, real: datetime) -> datetime:
        return self.simulated + (real - self.real) * self.speed


class LiveCity(AbstractContextManager["LiveCity"]):
    """Simulates the example city for as long as the block runs.

    Every run is a new city, so it deletes what an earlier run left in the database.

    One background thread writes to the database. Readers open their own connections.
    Everything else that threads share is protected by one lock, which the background
    thread holds only while it simulates a single second.
    """

    def __init__(
        self,
        open_database: Callable[[], Database],
        real_clock: Clock,
        *,
        settings: LiveSettings,
        scenario: ScenarioOptions,
    ) -> None:
        self._open_database = open_database
        self._owner: Database | None = None
        self._real_clock = real_clock
        self._lock = threading.Lock()
        self._settings = settings
        started_at = real_clock.now()
        self._pace = _Pace(started_at, started_at, settings.speed)
        self._clock = SimulatedClock(started_at)
        self._simulation = simulate_example_city(started_at, scenario)
        self._queue_changed = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="live-city", daemon=True)

    def __enter__(self) -> Self:
        owner = self._open_database()
        try:
            self._start_new_city(owner)
        except BaseException:
            owner.close()
            raise
        self._owner = owner
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stop.set()
        self._thread.join()
        if self._owner is not None:
            self._owner.close()

    def real_now(self) -> datetime:
        """Return the real time."""
        return self._real_clock.now()

    def simulated_now(self) -> datetime:
        """Return the time in the simulation."""
        return self._clock.now()

    def is_running(self) -> bool:
        """Return whether the city still moves."""
        return self._thread.is_alive()

    def read_overview(self) -> list[JunctionStatus]:
        """Return the state of all junctions at one consistent moment."""
        with closing(self._open_database()) as database, database.read_snapshot():
            return build_overview(database, self._clock).get()

    def get_settings(self) -> LiveSettings:
        """Return the current settings."""
        with self._lock:
            return self._settings

    def change_settings(self, settings: LiveSettings) -> None:
        """Replace the settings. The simulated time continues without a jump."""
        with self._lock:
            now = self._real_clock.now()
            self._pace = _Pace(now, self._pace.simulated_at(now), settings.speed)
            self._settings = settings

    def change_queue(self, junction_id: JunctionId, movement_id: MovementId, change: int) -> int:
        """Add or remove waiting vehicles and return the change that was possible."""
        with self._lock:
            changed = self._simulation.change_queue(junction_id, movement_id, change)
            self._queue_changed = self._queue_changed or changed != 0
            return changed

    def _start_new_city(self, database: Database) -> None:
        if not database.claim():
            raise DatabaseInUseError
        application = build_application(database, self._clock)
        delete_everything(database)
        for simulated in example_city():
            application.junctions.add(simulated.junction)
        for road in example_roads():
            application.roads.add(road)

    def _run(self) -> None:
        try:
            with closing(self._open_database()) as database:
                self._advance_until_stopped(database)
        except Exception:
            # The thread ends here, and the health check reports it.
            logger.exception("the simulation stopped because of an error")

    def _advance_until_stopped(self, database: Database) -> None:
        application = build_application(database, self._clock)
        control = build_control(database, self._clock, _control_policy(self._settings))
        runner = SimulationRunner(
            self._simulation, self._clock, application.ingestion, application.analysis, control
        )
        while not self._stop.is_set():
            with self._lock:
                # Derived from the real clock every time, so that delays never add up.
                due = self._pace.simulated_at(self._real_clock.now())
                ahead = self._simulation.now + STEP - due
                speed = self._pace.speed
                if ahead <= timedelta(0):
                    control.policy = _control_policy(self._settings)
                    # A person who changed a queue wants to see the effect at once.
                    runner.step(analyze_now=self._queue_changed)
                    self._queue_changed = False
            if ahead > timedelta(0):
                self._stop.wait(min(ahead.total_seconds() / speed, LONGEST_PAUSE_SECONDS))


def _control_policy(settings: LiveSettings) -> ControlPolicy:
    return ControlPolicy(is_adaptive=settings.smart_lights, has_green_wave=settings.green_wave)
