from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.domain.vehicle_queue import VehicleQueue

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
FORGET_AFTER = timedelta(seconds=100)
ARRIVED = SensorEventType.VEHICLE_ARRIVED
DEPARTED = SensorEventType.VEHICLE_DEPARTED


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def replay(
    *observations: tuple[float, SensorEventType], until: float, queue: Sequence[float] = ()
) -> VehicleQueue:
    events = [
        SensorEvent(
            EventId(f"e{number}"), JunctionId("j1"), MovementId("north_left"), event_type, at(time)
        )
        for number, (time, event_type) in enumerate(observations)
    ]
    start = VehicleQueue(tuple(at(arrival) for arrival in queue))
    return start.replay(events, at(until), FORGET_AFTER)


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
