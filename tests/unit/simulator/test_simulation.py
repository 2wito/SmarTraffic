from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.simulator.demand import Demand, constant_demand
from smart_traffic.simulator.simulation import (
    STEP,
    Accident,
    SimulatedJunction,
    TrafficSimulation,
)

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
J1 = JunctionId("j1")
NORTH = MovementId("north_straight_or_right")
ARRIVED = SensorEventType.VEHICLE_ARRIVED
DEPARTED = SensorEventType.VEHICLE_DEPARTED

type JunctionFactory = Callable[..., Junction]
type Simulate = Callable[..., tuple[TrafficSimulation, list[SensorEvent]]]


@pytest.fixture
def simulate(make_junction: JunctionFactory) -> Simulate:
    """Run one junction in which only the north has traffic."""

    def run(
        seconds: int, demand: Demand, seed: int = 1, accident: Accident | None = None
    ) -> tuple[TrafficSimulation, list[SensorEvent]]:
        junction = make_junction()
        demands = {movement.movement_id: constant_demand(0) for movement in junction.movements}
        simulated = SimulatedJunction(junction, demands | {NORTH: demand})
        simulation = TrafficSimulation([simulated], START, seed, [accident] if accident else [])
        return simulation, [event for _ in range(seconds) for event in simulation.step()]

    return run


def times(events: list[SensorEvent], event_type: SensorEventType) -> list[datetime]:
    return [event.occurred_at for event in events if event.event_type is event_type]


def accident(starts: int, lasts: int, movement_id: MovementId = NORTH) -> Accident:
    return Accident(J1, movement_id, timedelta(seconds=starts), timedelta(seconds=lasts))


def test_time_advances_one_second_per_step(simulate: Simulate) -> None:
    simulation, _ = simulate(90, constant_demand(0))

    assert simulation.now == START + 90 * STEP


def test_vehicles_leave_only_on_green_and_two_seconds_apart(simulate: Simulate) -> None:
    _, events = simulate(1200, constant_demand(30))
    departures = times(events, DEPARTED)

    assert departures
    assert all((moment - START) % timedelta(seconds=120) < 25 * STEP for moment in departures)
    gaps = [later - earlier for earlier, later in pairwise(departures)]
    assert min(gaps) >= timedelta(seconds=2)


def test_events_are_ordered_unique_and_already_happened(simulate: Simulate) -> None:
    simulation, events = simulate(600, constant_demand(30))
    moments = [event.occurred_at for event in events]

    assert moments == sorted(moments)
    assert len({event.event_id for event in events}) == len(events)
    assert moments[0] >= START
    assert moments[-1] < simulation.now


def test_vehicles_arrive_at_exact_moments_and_not_on_whole_seconds(simulate: Simulate) -> None:
    _, events = simulate(60, constant_demand(10))

    assert all(moment.microsecond for moment in times(events, ARRIVED))


def test_vehicle_never_leaves_before_it_arrives(simulate: Simulate) -> None:
    _, events = simulate(1200, constant_demand(5))
    waiting = 0
    for event in events:
        waiting += 1 if event.event_type is ARRIVED else -1
        assert waiting >= 0


def test_full_road_turns_vehicles_away(simulate: Simulate) -> None:
    simulation, _ = simulate(600, constant_demand(60))
    lane = simulation.lanes[J1, NORTH]

    assert lane.turned_away > 0
    assert lane.waiting <= 20


def test_same_seed_gives_the_same_traffic(simulate: Simulate) -> None:
    demand = Demand(2, 10)

    assert simulate(600, demand)[1] == simulate(600, demand)[1]
    assert simulate(600, demand)[1] != simulate(600, demand, seed=2)[1]


def test_accident_stops_departures_but_not_the_arriving_traffic(simulate: Simulate) -> None:
    demand = constant_demand(2)
    _, normal = simulate(480, demand)
    _, blocked = simulate(480, demand, accident=accident(120, 240))
    departures = times(blocked, DEPARTED)

    assert not [moment for moment in departures if 120 * STEP <= moment - START < 360 * STEP]
    assert [moment for moment in departures if moment - START >= 360 * STEP]
    assert times(blocked, ARRIVED) == times(normal, ARRIVED)


def test_accident_in_an_unknown_place_is_rejected(simulate: Simulate) -> None:
    with pytest.raises(InvalidValueError, match="unknown place"):
        simulate(1, constant_demand(1), accident=accident(0, 1, MovementId("ghost")))


def test_accident_with_negative_time_is_rejected() -> None:
    with pytest.raises(InvalidValueError):
        accident(-1, 10)


def test_every_movement_needs_a_demand(make_junction: JunctionFactory) -> None:
    with pytest.raises(InvalidValueError, match="demand"):
        SimulatedJunction(make_junction(), {NORTH: constant_demand(1)})
