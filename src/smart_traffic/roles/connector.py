"""The connector: turns traffic into sensor events. For now, the traffic is simulated."""

from datetime import timedelta
from typing import Final
from uuid import uuid4

from smart_traffic.application.city import LONGEST_LEAD, CityPart
from smart_traffic.application.ports import Clock
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.infrastructure.messaging.outbox import Outbox
from smart_traffic.infrastructure.postgres.city_repository import CityRepository
from smart_traffic.infrastructure.postgres.database import PostgresDatabase
from smart_traffic.infrastructure.sql.congestion_repository import SqlCongestionRepository
from smart_traffic.infrastructure.sql.green_period_repository import SqlGreenPeriodRepository
from smart_traffic.infrastructure.sql.junction_repository import SqlJunctionRepository
from smart_traffic.simulator.scenario import Scenario
from smart_traffic.simulator.simulation import STEP, TrafficSimulation

STANDBY_SECONDS: Final = 1.0
LONGEST_PAUSE_SECONDS: Final = 0.1
INSTANT: Final = timedelta(microseconds=1)
# After a longer break the city continues where it stood, instead of catching up.
LONGEST_DELAY: Final = 5 * LONGEST_LEAD


class WrongCityError(Exception):
    """The database was prepared for other junctions than those of the scenario."""


class ConnectorRole:
    """Moves the vehicles, one second at a time, and leads the time of the city.

    Only one connector works. Others wait to take its place. A new one continues with
    the vehicles that the last measurement saw.
    """

    def __init__(
        self, database: PostgresDatabase, clock: Clock, outbox: Outbox, scenario: Scenario
    ) -> None:
        self._database = database
        self._clock = clock
        self._outbox = outbox
        self._scenario = scenario
        self._city = CityRepository(database)
        self._congestion = SqlCongestionRepository(database)
        self._greens = SqlGreenPeriodRepository(database)
        self._junctions: dict[JunctionId, Junction] = {}
        self._simulation: TrafficSimulation | None = None

    def advance(self) -> float:
        """Simulate the next second if it is due."""
        if self._simulation is None:
            if not self._database.claim(CityPart.CONNECTOR):
                return STANDBY_SECONDS
            self._simulation = self._start()
        simulation = self._simulation
        real = self._clock.now()
        state = self._city.read()
        if state.due(real) - simulation.now > LONGEST_DELAY:
            state = self._city.update(lambda current: current.resumed(real))
        self._city.beat(CityPart.CONNECTOR)
        ahead = simulation.now + STEP - state.due(real)
        if ahead > timedelta(0):
            return min(ahead.total_seconds() / state.speed, LONGEST_PAUSE_SECONDS)
        self._change_queues(simulation)
        self._outbox.put(simulation.step(self._read_greens(simulation)))
        self._city.report_reached(simulation.now)
        return 0

    def _start(self) -> TrafficSimulation:
        state = self._city.read()
        run_id = f"sim-{uuid4().hex[:12]}"
        simulation = self._scenario.simulate(state.reached, run_id)
        self._junctions = {
            junction.junction_id: junction
            for junction in SqlJunctionRepository(self._database).list_all()
        }
        expected = {junction.junction_id for junction in self._scenario.junctions()}
        if not expected <= self._junctions.keys():
            raise WrongCityError(
                f"The database holds the junctions {sorted(self._junctions)}, "
                f"but the traffic is of {sorted(expected)}."
            )
        for junction_id in self._junctions:
            latest = self._congestion.get_latest(junction_id)
            for item in latest.movements if latest else ():
                waiting = item.measurement.queue_length
                simulation.restore_queue(junction_id, item.movement_id, waiting)
        return simulation

    def _change_queues(self, simulation: TrafficSimulation) -> None:
        for request in self._city.list_queue_changes():
            place = (request.junction_id, request.movement_id)
            changed = simulation.possible_change(*place, request.change)
            # Answered first: if the person stopped waiting, nothing may change.
            if self._city.answer_queue_change(request.change_id, changed):
                simulation.change_queue(*place, changed)

    def _read_greens(
        self, simulation: TrafficSimulation
    ) -> dict[JunctionId, frozenset[MovementId]]:
        now = simulation.now
        return {
            junction_id: frozenset[MovementId]().union(
                *(
                    junction.get_phase(green.phase_id).movement_ids
                    for green in self._greens.list_between(junction_id, now, now + INSTANT)
                )
            )
            for junction_id, junction in self._junctions.items()
        }
