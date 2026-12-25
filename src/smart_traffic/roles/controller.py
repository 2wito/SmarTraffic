"""The controller: measures the traffic and decides about the lights."""

from datetime import timedelta
from typing import Final

from smart_traffic.application.analysis import AnalysisService
from smart_traffic.application.city import CityPart, CityState
from smart_traffic.application.control import ControlPolicy, SignalControlService
from smart_traffic.application.ports import Clock
from smart_traffic.bootstrap import build_application, build_control
from smart_traffic.infrastructure.postgres.city_repository import CityRepository
from smart_traffic.infrastructure.postgres.database import PostgresDatabase
from smart_traffic.roles.clock import CityClock
from smart_traffic.roles.policies import ANALYSIS_POLICY, HISTORY, INGESTION_POLICY

STANDBY_SECONDS: Final = 1.0
TICK: Final = timedelta(seconds=1)
LONGEST_ANALYSIS_INTERVAL: Final = timedelta(seconds=10)
# A person who changes something should not wait longer to see the effect.
REAL_ANALYSIS_INTERVAL: Final = timedelta(seconds=2)
CLEANING_INTERVAL: Final = timedelta(hours=1)


class ControllerRole:
    """Decides alone. Others wait to take its place if it fails.

    The lock that proves it belongs to the same connection that writes the lights. One
    that lost its lock can therefore not write any more.
    """

    def __init__(self, database: PostgresDatabase, clock: Clock) -> None:
        self._database = database
        self._city = CityRepository(database)
        self._clock = CityClock(clock, self._city.read())
        self._services: tuple[AnalysisService, SignalControlService] | None = None
        self._next_analysis = self._next_cleaning = self._clock.now()

    def advance(self) -> float:
        """Bring the measurements and the lights up to date."""
        if self._services is None:
            if not self._database.claim(CityPart.CONTROLLER):
                return STANDBY_SECONDS
            self._services = self._start()
        analysis, control = self._services
        state = self._city.read()
        now = self._clock.update(state)
        control.policy = _policy(state)
        control.tick()
        if now >= self._next_analysis:
            analysis.analyze_all(update_alerts=state.is_traffic_known(now))
            interval = max(TICK, REAL_ANALYSIS_INTERVAL * state.speed)
            self._next_analysis = now + min(interval, LONGEST_ANALYSIS_INTERVAL)
        if now >= self._next_cleaning:
            self._city.delete_history(now - HISTORY)
            self._next_cleaning = now + CLEANING_INTERVAL
        self._city.beat(CityPart.CONTROLLER)
        return TICK.total_seconds() / state.speed / 2

    def _start(self) -> tuple[AnalysisService, SignalControlService]:
        application = build_application(
            self._database, self._clock, INGESTION_POLICY, ANALYSIS_POLICY
        )
        control = build_control(self._database, self._clock, _policy(self._city.read()))
        return application.analysis, control


def _policy(state: CityState) -> ControlPolicy:
    return ControlPolicy(is_adaptive=state.smart_lights, has_green_wave=state.green_wave)
