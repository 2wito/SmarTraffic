"""A city that keeps running in the background while others look at it."""

import logging
import threading
from contextlib import AbstractContextManager, closing
from datetime import datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Final, Self

from smart_traffic.application.overview import JunctionStatus, OverviewService
from smart_traffic.application.ports import Clock
from smart_traffic.bootstrap import Application, build_application
from smart_traffic.infrastructure.sqlite.alert_repository import SqliteAlertRepository
from smart_traffic.infrastructure.sqlite.congestion_repository import SqliteCongestionRepository
from smart_traffic.infrastructure.sqlite.connection import open_connection, read_snapshot
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository
from smart_traffic.simulator.clock import SimulatedClock
from smart_traffic.simulator.runner import SimulationRunner
from smart_traffic.simulator.scenario import EXAMPLE_ACCIDENT, example_city
from smart_traffic.simulator.simulation import STEP, TrafficSimulation

logger = logging.getLogger(__name__)

LONGEST_PAUSE_SECONDS: Final = 0.5


class LiveCity(AbstractContextManager["LiveCity"]):
    """Simulates the example city for as long as the block runs.

    One background thread writes. Readers open their own connections, so they can
    be called from any thread.
    """

    def __init__(
        self, database: Path, real_clock: Clock, *, speed: float, seed: int, accident: bool
    ) -> None:
        self.speed = speed
        self._database = database
        self._real_clock = real_clock
        self._started_at = real_clock.now()
        self.clock = SimulatedClock(self._started_at)
        self._simulation = TrafficSimulation(
            example_city(), self._started_at, seed, [EXAMPLE_ACCIDENT] if accident else []
        )
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="live-city", daemon=True)

    def __enter__(self) -> Self:
        with closing(open_connection(self._database)) as connection:
            application = build_application(connection, self.clock)
            for simulated in example_city():
                application.junctions.add(simulated.junction)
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

    def is_running(self) -> bool:
        """Return whether the city still moves."""
        return self._thread.is_alive()

    def read_overview(self) -> list[JunctionStatus]:
        """Return the state of all junctions at one consistent moment."""
        with closing(open_connection(self._database)) as connection, read_snapshot(connection):
            return OverviewService(
                SqliteJunctionRepository(connection),
                SqliteCongestionRepository(connection),
                SqliteAlertRepository(connection),
            ).get()

    def _run(self) -> None:
        try:
            with closing(open_connection(self._database)) as connection:
                self._advance_until_stopped(build_application(connection, self.clock))
        except Exception:
            # The thread ends here, and the health check reports it.
            logger.exception("the simulation stopped because of an error")

    def _advance_until_stopped(self, application: Application) -> None:
        runner = SimulationRunner(
            self._simulation, self.clock, application.ingestion, application.analysis
        )
        while not self._stop.is_set():
            ahead = self._simulation.now + STEP - self._due_time()
            if ahead <= timedelta(0):
                runner.step()
            else:
                pause = ahead.total_seconds() / self.speed
                self._stop.wait(min(pause, LONGEST_PAUSE_SECONDS))

    def _due_time(self) -> datetime:
        """Return where the simulated time should be by now.

        Derived from the real clock every time, so that delays never accumulate.
        """
        return self._started_at + (self._real_clock.now() - self._started_at) * self.speed
