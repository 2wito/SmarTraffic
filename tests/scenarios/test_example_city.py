"""The whole system, from simulated vehicles to scores and alerts."""

from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from smart_traffic.bootstrap import Application, build_application
from smart_traffic.domain.alert import AlertKind
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.infrastructure.sqlite.connection import open_connection
from smart_traffic.simulator.clock import SimulatedClock
from smart_traffic.simulator.runner import SimulationRunner
from smart_traffic.simulator.scenario import EXAMPLE_ACCIDENT, example_city
from smart_traffic.simulator.simulation import TrafficSimulation

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
TWENTY_MINUTES = timedelta(minutes=20)


@dataclass
class City:
    application: Application
    simulation: TrafficSimulation
    clock: SimulatedClock

    def run(self) -> Iterator[list[JunctionCongestion]]:
        """Return the results of every analysis."""
        results: list[list[JunctionCongestion]] = []
        runner = SimulationRunner(
            self.simulation, self.clock, self.application.ingestion, self.application.analysis
        )
        for _ in range(TWENTY_MINUTES // timedelta(seconds=10)):
            runner.run(timedelta(seconds=10), results.append)
            yield results[-1]


@pytest.fixture
def city(tmp_path: Path) -> Iterator[City]:
    with closing(open_connection(tmp_path / "city.db")) as connection:
        clock = SimulatedClock(START)
        application = build_application(connection, clock)
        junctions = example_city()
        for simulated in junctions:
            application.junctions.add(simulated.junction)
        simulation = TrafficSimulation(junctions, START, 1, [EXAMPLE_ACCIDENT])
        yield City(application, simulation, clock)


def test_measured_queues_equal_the_real_ones_all_the_time(city: City) -> None:
    for results in city.run():
        measured = {
            (result.junction_id, movement.movement_id): movement.measurement.queue_length
            for result in results
            for movement in result.movements
        }

        assert measured == {place: lane.waiting for place, lane in city.simulation.lanes.items()}


def test_busy_junction_scores_above_the_quiet_one(city: City) -> None:
    totals: dict[str, float] = {}
    for results in city.run():
        for result in results:
            score = result.score.value
            totals[result.junction_id] = totals.get(result.junction_id, 0) + score

    assert totals["center"] > totals["station"] > totals["park"]


def test_accident_is_reported_until_traffic_moves_and_the_jam_clears(city: City) -> None:
    reported: dict[AlertKind, list[timedelta]] = {kind: [] for kind in AlertKind}
    for _ in city.run():
        for alert in city.application.alerts.list_active(EXAMPLE_ACCIDENT.junction_id):
            assert alert.movement_id == EXAMPLE_ACCIDENT.movement_id
            reported[alert.kind].append(city.clock.now() - START)

    incident, jam = reported[AlertKind.POSSIBLE_INCIDENT], reported[AlertKind.LONG_WAIT]
    ends_at = EXAMPLE_ACCIDENT.starts_after + EXAMPLE_ACCIDENT.duration
    one_cycle = timedelta(seconds=120)
    assert EXAMPLE_ACCIDENT.starts_after < incident[0] < ends_at
    assert ends_at <= incident[-1] <= ends_at + one_cycle
    assert incident[-1] < jam[0]
    assert jam[-1] < TWENTY_MINUTES
