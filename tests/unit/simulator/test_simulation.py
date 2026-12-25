from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from tests.builders import constant_demand

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.simulator.demand import Demand
from smart_traffic.simulator.simulation import (
    STEP,
    Accident,
    EmergencyCall,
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
    """Run one junction in which only the north has traffic.

    The north gets 25 seconds of green at the start of every two minutes.
    """

    def run(
        seconds: int, demand: Demand, seed: int = 1, accident: Accident | None = None
    ) -> tuple[TrafficSimulation, list[SensorEvent]]:
        junction = make_junction()
        demands = {movement.movement_id: constant_demand(0) for movement in junction.movements}
        simulated = SimulatedJunction(junction, demands | {NORTH: demand})
        simulation = TrafficSimulation(
            [simulated], START, seed, accidents=[accident] if accident else []
        )
        events = []
        for second in range(seconds):
            green = frozenset([NORTH]) if second % 120 < 25 else frozenset[MovementId]()
            events.extend(simulation.step({J1: green}))
        return simulation, events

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


def test_emergency_vehicle_is_detected_once(make_junction: JunctionFactory) -> None:
    junction = make_junction()
    quiet = {movement.movement_id: constant_demand(0) for movement in junction.movements}
    call = EmergencyCall(J1, NORTH, timedelta(seconds=2.5))
    simulation = TrafficSimulation(
        [SimulatedJunction(junction, quiet)], START, 1, emergencies=[call]
    )

    events = [event for _ in range(10) for event in simulation.step({J1: frozenset()})]

    assert [(event.event_type, event.occurred_at) for event in events] == [
        (SensorEventType.EMERGENCY_VEHICLE_DETECTED, START + timedelta(seconds=2.5))
    ]


def test_waiting_time_of_all_vehicles_is_added_up(simulate: Simulate) -> None:
    simulation, events = simulate(600, constant_demand(3))
    lane = simulation.lanes[J1, NORTH]
    arrived, departed = times(events, ARRIVED), times(events, DEPARTED)
    exact = sum(
        (
            (departed[index] if index < len(departed) else simulation.now) - arrival
            for index, arrival in enumerate(arrived)
        ),
        timedelta(0),
    )

    assert lane.served == len(departed)
    assert lane.total_wait == exact


def test_longest_wait_includes_vehicles_that_still_wait(simulate: Simulate) -> None:
    simulation, events = simulate(100, constant_demand(3), accident=accident(0, 100))

    assert simulation.lanes[J1, NORTH].longest_wait == simulation.now - events[0].occurred_at


def simulation_of(*junctions: Junction, links: Sequence[RoadLink] = ()) -> TrafficSimulation:
    """Junctions without any traffic of their own."""
    empty = [
        SimulatedJunction(
            junction,
            {movement.movement_id: constant_demand(0) for movement in junction.movements},
        )
        for junction in junctions
    ]
    return TrafficSimulation(empty, START, 1, links=links)


def test_added_vehicles_wait_are_reported_and_leave_on_green(
    make_junction: JunctionFactory,
) -> None:
    simulation = simulation_of(make_junction())
    simulation.step({J1: frozenset()})

    assert simulation.change_queue(J1, NORTH, 3) == 3
    events = simulation.step({J1: frozenset([NORTH])})

    assert [event.event_type for event in events] == [ARRIVED] * 3 + [DEPARTED]
    assert simulation.lanes[J1, NORTH].waiting == 2


def test_removed_vehicles_are_reported_but_not_counted_as_served(
    make_junction: JunctionFactory,
) -> None:
    simulation = simulation_of(make_junction())
    simulation.change_queue(J1, NORTH, 5)

    assert simulation.change_queue(J1, NORTH, -2) == -2
    events = simulation.step({J1: frozenset()})

    assert [event.event_type for event in events] == [ARRIVED] * 5 + [DEPARTED] * 2
    assert simulation.lanes[J1, NORTH].waiting == 3
    assert simulation.lanes[J1, NORTH].served == 0


def test_queue_change_stops_at_a_full_and_at_an_empty_lane(make_junction: JunctionFactory) -> None:
    simulation = simulation_of(make_junction())

    assert simulation.change_queue(J1, NORTH, -1) == 0
    assert simulation.change_queue(J1, NORTH, 15) == 15
    assert simulation.change_queue(J1, NORTH, 15) == 5
    assert simulation.change_queue(J1, NORTH, 1) == 0
    assert simulation.change_queue(J1, NORTH, 0) == 0
    assert simulation.change_queue(J1, NORTH, -100) == -20


def test_queue_of_an_unknown_lane_cannot_be_changed(make_junction: JunctionFactory) -> None:
    with pytest.raises(LookupError):
        simulation_of(make_junction()).change_queue(J1, MovementId("ghost"), 1)


def test_vehicles_drive_on_to_the_next_junction(make_junction: JunctionFactory) -> None:
    j2 = JunctionId("j2")
    road = RoadLink(J1, NORTH, j2, NORTH, timedelta(seconds=30), 1.0)
    simulation = simulation_of(make_junction(), make_junction(junction_id=j2), links=[road])
    simulation.change_queue(J1, NORTH, 5)
    events = [
        event
        for _ in range(60)
        for event in simulation.step({J1: frozenset([NORTH]), j2: frozenset()})
    ]

    left = [event.occurred_at for event in events if event.event_type is DEPARTED]
    arrived = [event.occurred_at for event in events if event.junction_id == j2]
    assert len(left) == len(arrived) == 5
    for departure, arrival in zip(left, arrived, strict=True):
        assert timedelta(seconds=20) <= arrival - departure <= timedelta(seconds=40)


def test_some_vehicles_turn_off_before_the_next_junction(make_junction: JunctionFactory) -> None:
    j2 = JunctionId("j2")
    road = RoadLink(J1, NORTH, j2, NORTH, timedelta(seconds=30), 0.5)
    simulation = simulation_of(make_junction(), make_junction(junction_id=j2), links=[road])
    for _ in range(400):
        simulation.change_queue(J1, NORTH, 1)
        simulation.step({J1: frozenset([NORTH]), j2: frozenset([NORTH])})

    first, second = simulation.lanes[J1, NORTH], simulation.lanes[j2, NORTH]
    assert second.from_junction.vehicles == pytest.approx(first.served / 2, rel=0.3)
    assert second.from_junction.stopped == 0


def reported_share(make_junction: JunctionFactory, missed: float) -> float:
    junction = make_junction()
    demand = {movement.movement_id: constant_demand(20) for movement in junction.movements}
    simulation = TrafficSimulation(
        [SimulatedJunction(junction, demand)], START, 1, missed_events=missed
    )
    everything = frozenset(demand)
    events = [event for _ in range(1200) for event in simulation.step({J1: everything})]
    happened = sum(2 * lane.served + lane.waiting for lane in simulation.lanes.values())
    return len(events) / happened


@pytest.mark.parametrize("missed", [0, 0.1, 1])
def test_sensors_miss_the_given_share_of_events(
    make_junction: JunctionFactory, missed: float
) -> None:
    assert reported_share(make_junction, missed) == pytest.approx(1 - missed, abs=0.02)


@pytest.mark.parametrize("missed", [-0.1, 1.1, float("nan")])
def test_impossible_share_of_missed_events_is_rejected(
    make_junction: JunctionFactory, missed: float
) -> None:
    with pytest.raises(InvalidValueError, match="missed_events"):
        reported_share(make_junction, missed)
