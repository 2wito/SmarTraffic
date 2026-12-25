"""The whole system, from simulated vehicles to lights, scores and alerts."""

import sqlite3
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from itertools import combinations, groupby, pairwise
from pathlib import Path

import pytest

from smart_traffic.application.control import ControlPolicy
from smart_traffic.city import City, build_city
from smart_traffic.comparison import CityResult, Lights, compare_controls
from smart_traffic.domain.alert import AlertKind
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.sensor_event import SensorEvent
from smart_traffic.infrastructure.sqlite.connection import open_connection
from smart_traffic.simulator.scenario import EXAMPLE_ACCIDENT, ScenarioOptions, example_city
from smart_traffic.simulator.simulation import TrafficSimulation

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
TWENTY_MINUTES = timedelta(minutes=20)

type Greens = Mapping[JunctionId, frozenset[MovementId]]
type CityFactory = Callable[..., City]


@pytest.fixture
def make_city(tmp_path: Path) -> Iterator[CityFactory]:
    connections: list[sqlite3.Connection] = []

    def factory(
        *,
        adaptive: bool = True,
        accident: bool = False,
        emergency: bool = False,
        seed: int = 1,
        missed_events: float = 0,
    ) -> City:
        connection = open_connection(tmp_path / f"city{len(connections)}.db")
        connections.append(connection)
        options = ScenarioOptions(
            seed=seed, accident=accident, emergencies=emergency, missed_events=missed_events
        )
        return build_city(connection, START, options, ControlPolicy(is_adaptive=adaptive))

    yield factory
    for connection in connections:
        connection.close()


def run(city: City) -> Iterator[list[JunctionCongestion]]:
    """Run for 20 minutes and return the results of every analysis."""
    while city.clock.now() < START + TWENTY_MINUTES:
        results = city.runner.step()
        if results is not None:
            yield results


def test_measured_queues_equal_the_real_ones_all_the_time(make_city: CityFactory) -> None:
    city = make_city(accident=True, emergency=True)
    for results in run(city):
        measured = {
            (result.junction_id, movement.movement_id): movement.measurement.queue_length
            for result in results
            for movement in result.movements
        }

        assert measured == {place: lane.waiting for place, lane in city.simulation.lanes.items()}


def test_lights_are_always_safe(make_city: CityFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Checks what the vehicles see, without trusting any code of the control."""
    seen: list[Greens] = []
    original_step = TrafficSimulation.step

    def recording_step(simulation: TrafficSimulation, greens: Greens) -> list[SensorEvent]:
        seen.append(dict(greens))
        return original_step(simulation, greens)

    monkeypatch.setattr(TrafficSimulation, "step", recording_step)
    list(run(make_city(accident=True, emergency=True)))

    for junction in (simulated.junction for simulated in example_city()):
        lights = [
            (green, len(list(group)))
            for green, group in groupby(greens[junction.junction_id] for greens in seen)
        ]
        assert len(lights) > 20
        for green, length in lights[:-1]:
            movements = [junction.get_movement(item) for item in green]
            assert not any(a.conflicts_with(b) for a, b in combinations(movements, 2))
            assert length >= (10 if green else 5)
        assert not any(green and following for (green, _), (following, _) in pairwise(lights))


def test_nobody_waits_long_enough_for_an_alert(make_city: CityFactory) -> None:
    city = make_city()
    for results in run(city):
        for result in results:
            assert not city.application.alerts.list_active(result.junction_id)


def test_smart_lights_and_green_wave_reduce_the_waits() -> None:
    results = compare_controls(ScenarioOptions(), TWENTY_MINUTES, runs=2)
    fixed, planned, smart, wave = (results[lights] for lights in Lights)

    for junction_id, before in fixed.junctions.items():
        assert smart.junctions[junction_id].average_wait < 0.6 * before.average_wait
    assert smart.total.turned_away <= fixed.total.turned_away
    assert smart.total.average_wait < 0.9 * planned.total.average_wait
    assert wave.total.average_wait < 1.05 * smart.total.average_wait
    assert stopped(wave) < 0.75 * stopped(smart)


def stopped(result: CityResult) -> float:
    return result.main_road.stopped / result.main_road.vehicles


def test_busiest_junction_has_the_highest_scores(make_city: CityFactory) -> None:
    totals: dict[str, float] = {}
    for results in run(make_city()):
        for result in results:
            score = result.score.value
            totals[result.junction_id] = totals.get(result.junction_id, 0) + score

    assert max(totals, key=lambda junction_id: totals[junction_id]) == "center"


@pytest.mark.parametrize("adaptive", [True, False])
def test_accident_is_reported_until_traffic_moves(make_city: CityFactory, adaptive: bool) -> None:
    city = make_city(accident=True, adaptive=adaptive)
    reported: list[timedelta] = []
    for _ in run(city):
        for alert in city.application.alerts.list_active(EXAMPLE_ACCIDENT.junction_id):
            assert alert.movement_id == EXAMPLE_ACCIDENT.movement_id
            if alert.kind is AlertKind.POSSIBLE_INCIDENT:
                reported.append(city.clock.now() - START)

    ends_at = EXAMPLE_ACCIDENT.starts_after + EXAMPLE_ACCIDENT.duration
    assert EXAMPLE_ACCIDENT.starts_after < reported[0] < ends_at
    assert ends_at - timedelta(seconds=10) <= reported[-1] <= ends_at + timedelta(minutes=4)


def test_sensors_that_miss_vehicles_do_not_flood_the_operator_with_alerts() -> None:
    options = ScenarioOptions(missed_events=0.05)
    results = compare_controls(options, timedelta(minutes=30), runs=2)

    wave = results[Lights.GREEN_WAVE]
    assert wave.alerts <= 3  # in three junction hours
    assert wave.total.average_wait < 0.9 * results[Lights.PLANNED].total.average_wait


@pytest.mark.parametrize("seed", range(5))
def test_accident_is_found_even_when_sensors_miss_vehicles(
    make_city: CityFactory, seed: int
) -> None:
    city = make_city(accident=True, seed=seed, missed_events=0.1)
    found_at = [
        city.clock.now() - START
        for _ in run(city)
        for alert in city.application.alerts.list_active(EXAMPLE_ACCIDENT.junction_id)
        if alert.movement_id == EXAMPLE_ACCIDENT.movement_id
        and alert.kind is AlertKind.POSSIBLE_INCIDENT
    ]

    ends_at = EXAMPLE_ACCIDENT.starts_after + EXAMPLE_ACCIDENT.duration
    assert found_at
    assert found_at[0] < ends_at
