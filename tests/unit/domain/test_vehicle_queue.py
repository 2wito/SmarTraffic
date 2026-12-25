from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

import pytest

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.domain.vehicle_queue import QueueRules, VehicleQueue

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
RULES = QueueRules(forget_after=timedelta(seconds=100))
ARRIVED = SensorEventType.VEHICLE_ARRIVED
DEPARTED = SensorEventType.VEHICLE_DEPARTED


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def replay(
    *observations: tuple[float, SensorEventType],
    until: float,
    queue: Sequence[float] = (),
    greens: Sequence[tuple[float, float]] = (),
    rules: QueueRules = RULES,
) -> VehicleQueue:
    events = [
        SensorEvent(
            EventId(f"e{number}"), JunctionId("j1"), MovementId("north_left"), event_type, at(time)
        )
        for number, (time, event_type) in enumerate(observations)
    ]
    start = VehicleQueue(tuple(at(arrival) for arrival in queue))
    return start.replay(events, at(until), rules, [(at(a), at(b)) for a, b in greens])


def test_empty_queue_has_no_wait() -> None:
    queue = VehicleQueue()

    assert len(queue) == 0
    assert queue.longest_wait(START) == timedelta(0)


def test_first_vehicle_to_arrive_leaves_first() -> None:
    queue = replay((0, ARRIVED), (5, ARRIVED), (8, DEPARTED), until=20)

    assert queue.arrivals == (at(5),)
    assert queue.longest_wait(at(20)) == timedelta(seconds=15)


def test_departure_from_an_empty_queue_is_ignored() -> None:
    queue = replay((0, DEPARTED), (1, DEPARTED), (2, ARRIVED), until=3)

    assert queue.arrivals == (at(2),)


def test_earlier_vehicles_stay_in_the_queue() -> None:
    queue = replay((10, ARRIVED), (11, DEPARTED), until=12, queue=[1, 2])

    assert queue.arrivals == (at(2), at(10))


@pytest.mark.parametrize(
    "event_type",
    [SensorEventType.PEDESTRIAN_REQUESTED, SensorEventType.EMERGENCY_VEHICLE_DETECTED],
)
def test_other_events_do_not_change_the_queue(event_type: SensorEventType) -> None:
    assert len(replay((0, ARRIVED), (1, event_type), until=2)) == 1


@pytest.mark.parametrize(("until", "expected"), [(100, 1), (100.001, 0)])
def test_vehicle_that_waited_too_long_is_forgotten(until: float, expected: int) -> None:
    assert len(replay((0, ARRIVED), until=until)) == expected


def test_forgotten_vehicle_does_not_absorb_a_later_departure() -> None:
    queue = replay((0, ARRIVED), (150, ARRIVED), (160, DEPARTED), until=170)

    assert len(queue) == 0


def test_clock_set_back_does_not_produce_a_negative_wait() -> None:
    assert VehicleQueue((at(10),)).longest_wait(START) == timedelta(0)


def test_vehicles_arriving_at_the_same_instant_are_all_counted() -> None:
    assert len(replay((5, ARRIVED), (5, ARRIVED), (5, ARRIVED), until=6)) == 3


def test_queue_is_blocked_since_its_last_movement() -> None:
    assert VehicleQueue().blocked_since is None
    assert replay((0, ARRIVED), (5, ARRIVED), until=9).blocked_since == at(0)
    assert replay((0, ARRIVED), (5, ARRIVED), (8, DEPARTED), until=9).blocked_since == at(8)
    assert replay((1, DEPARTED), (5, ARRIVED), until=9).blocked_since == at(5)


def test_departure_is_remembered_even_from_an_empty_queue() -> None:
    queue = replay((3, DEPARTED), until=9)

    assert queue.has_moved_since(at(2))
    assert not queue.has_moved_since(at(3))
    assert not VehicleQueue().has_moved_since(at(0))


GREEN = [(10.0, 40.0)]


@pytest.mark.parametrize(
    ("until", "left"),
    [pytest.param(17.9, 1, id="not yet proven"), pytest.param(18, 0, id="empty for 6 seconds")],
)
def test_vehicle_that_does_not_use_a_moving_green_was_missed(until: float, left: int) -> None:
    """Two arrived, but the sensor saw only one of them leave."""
    queue = replay((0, ARRIVED), (1, ARRIVED), (12, DEPARTED), until=until, greens=GREEN)

    assert len(queue) == left


def test_real_vehicle_is_kept_when_a_missed_one_is_dropped() -> None:
    queue = replay(
        (0, ARRIVED), (1, ARRIVED), (12, DEPARTED), (17, ARRIVED), until=20, greens=GREEN
    )

    assert queue.arrivals == (at(17),)


@pytest.mark.parametrize(
    "greens",
    [
        pytest.param([], id="lights unknown"),
        pytest.param([(10.0, 17.9)], id="green too short to prove it"),
        pytest.param([(0.0, 5.0), (20.0, 60.0)], id="left on red"),
        pytest.param([(13.0, 60.0)], id="nobody left in this green"),
    ],
)
def test_queue_is_kept_without_proof(greens: list[tuple[float, float]]) -> None:
    queue = replay((0, ARRIVED), (1, ARRIVED), (12, DEPARTED), until=60, greens=greens)

    assert len(queue) == 1


def test_road_that_becomes_blocked_during_green_keeps_its_queue() -> None:
    arrivals = [(float(second), ARRIVED) for second in range(8)]
    queue = replay(*arrivals, (12, DEPARTED), (14, DEPARTED), until=39, greens=GREEN)

    assert len(queue) == 6
    assert queue.blocked_since == at(14)


def test_more_mistakes_are_believable_after_many_vehicles() -> None:
    """Forty vehicles arrived and the sensor missed six of them leaving."""
    arrivals = [(second / 10, ARRIVED) for second in range(40)]
    departures = [(10 + second, DEPARTED) for second in range(34)]
    queue = replay(*arrivals, *departures, until=60, greens=[(10, 60)])

    assert len(queue) == 0


@pytest.mark.parametrize(
    "build",
    [
        lambda: QueueRules(forget_after=timedelta(0)),
        lambda: QueueRules(empty_after=timedelta(seconds=-1)),
        lambda: QueueRules(most_mistakes=-1),
        lambda: QueueRules(mistake_share=1.1),
    ],
)
def test_impossible_rules_are_rejected(build: Callable[[], QueueRules]) -> None:
    with pytest.raises(InvalidValueError):
        build()


def test_judgement_does_not_depend_on_when_the_queue_is_looked_at() -> None:
    """Vehicles that stayed on green must not vanish once others are forgotten."""
    observations = [(0.0, ARRIVED)] * 3 + [(9.0, ARRIVED)] * 3 + [(11.0, DEPARTED)]
    at_once = replay(*observations, until=105, greens=GREEN)
    earlier = replay(*observations, until=102, greens=GREEN)
    in_steps = earlier.replay([], at(105), RULES, [(at(10), at(40))])

    assert len(at_once) == 3
    assert at_once == in_steps == in_steps.replay([], at(106), RULES, [(at(10), at(40))])


def test_road_that_was_blocked_is_corrected_after_it_moves_again() -> None:
    arrivals = [(float(second), ARRIVED) for second in range(6)]
    first_green = [(12.0, DEPARTED)]
    second_green = [(62.0, DEPARTED), (64.0, DEPARTED), (66.0, DEPARTED)]
    queue = replay(*arrivals, *first_green, *second_green, until=80, greens=[(10, 40), (60, 90)])

    assert len(queue) == 0


def test_vehicles_too_old_to_be_believed_do_not_count_as_a_blocked_road() -> None:
    observations = [(0.0, ARRIVED)] * 3 + [(50.0, ARRIVED)] * 3 + [(99.0, DEPARTED)]

    assert len(replay(*observations, until=105, greens=[(95, 120)])) == 0
