from datetime import UTC, datetime, timedelta

from tests.fakes import InMemoryEvents, InMemoryRoads

from smart_traffic.application.forecast import ArrivalForecast
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
A, B = JunctionId("a"), JunctionId("b")
NORTH, EAST = MovementId("north"), MovementId("east")
ROAD = RoadLink(A, NORTH, B, NORTH, timedelta(seconds=30), 0.8)


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)


def forecast(*events: tuple[float, MovementId, SensorEventType]) -> ArrivalForecast:
    """Build a forecast from events at junction A, given by their age in seconds."""
    stored = InMemoryEvents()
    for number, (age, movement_id, event_type) in enumerate(events):
        event_id = EventId(f"e{number}")
        stored.add(SensorEvent(event_id, A, movement_id, event_type, NOW - seconds(age)))
    return ArrivalForecast(InMemoryRoads(ROAD), stored)


LEFT = SensorEventType.VEHICLE_DEPARTED


def test_departures_become_arrivals_after_the_travel_time() -> None:
    (platoon,) = forecast((20, NORTH, LEFT), (5, NORTH, LEFT)).platoons(B, NOW)

    assert platoon.arrivals == (NOW + seconds(10), NOW + seconds(25))
    assert platoon.size == 1.6


def test_vehicle_that_should_have_arrived_is_no_longer_expected() -> None:
    assert not forecast((30.001, NORTH, LEFT)).platoons(B, NOW)
    assert len(forecast((30, NORTH, LEFT)).platoons(B, NOW)) == 1


def test_only_departures_on_the_connected_movement_count() -> None:
    other_events = forecast((5, EAST, LEFT), (5, NORTH, SensorEventType.VEHICLE_ARRIVED))

    assert not other_events.platoons(B, NOW)


def test_junction_without_roads_expects_nothing() -> None:
    assert not forecast((5, NORTH, LEFT)).platoons(A, NOW)
