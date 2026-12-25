import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.fakes import FakeClock, InMemoryEvents, InMemoryJunctions

from smart_traffic.application.ingestion import (
    IngestionPolicy,
    IngestionResult,
    IngestionService,
)
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
TICK = timedelta(microseconds=1)
POLICY = IngestionPolicy(max_clock_skew=timedelta(seconds=2), max_delay=timedelta(seconds=60))
EVENT = SensorEvent(
    EventId("e1"),
    JunctionId("j1"),
    MovementId("north_left"),
    SensorEventType.VEHICLE_ARRIVED,
    NOW,
)


@pytest.fixture
def events() -> InMemoryEvents:
    return InMemoryEvents()


@pytest.fixture
def service(make_junction: Callable[..., Junction], events: InMemoryEvents) -> IngestionService:
    return IngestionService(InMemoryJunctions(make_junction()), events, FakeClock(NOW), POLICY)


@pytest.mark.parametrize("event_type", SensorEventType)
def test_every_event_type_is_stored(
    service: IngestionService, events: InMemoryEvents, event_type: SensorEventType
) -> None:
    event = replace(EVENT, event_type=event_type)

    assert service.ingest(event) is IngestionResult.ACCEPTED
    assert list(events.stored.values()) == [event]


def test_repeated_event_is_stored_once(service: IngestionService, events: InMemoryEvents) -> None:
    service.ingest(EVENT)

    assert service.ingest(replace(EVENT)) is IngestionResult.DUPLICATE
    assert len(events.stored) == 1


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (replace(EVENT, junction_id=JunctionId("ghost")), IngestionResult.UNKNOWN_JUNCTION),
        (replace(EVENT, movement_id=MovementId("ghost")), IngestionResult.UNKNOWN_MOVEMENT),
    ],
)
def test_event_from_an_unknown_sensor_is_not_stored(
    service: IngestionService,
    events: InMemoryEvents,
    event: SensorEvent,
    expected: IngestionResult,
) -> None:
    assert service.ingest(event) is expected
    assert not events.stored


@pytest.mark.parametrize(
    ("occurred_at", "expected"),
    [
        (NOW + POLICY.max_clock_skew, IngestionResult.ACCEPTED),
        (NOW + POLICY.max_clock_skew + TICK, IngestionResult.FROM_THE_FUTURE),
        (NOW - POLICY.max_delay, IngestionResult.ACCEPTED),
        (NOW - POLICY.max_delay - TICK, IngestionResult.TOO_LATE),
    ],
)
def test_event_time_limits_are_inclusive(
    service: IngestionService,
    events: InMemoryEvents,
    occurred_at: datetime,
    expected: IngestionResult,
) -> None:
    assert service.ingest(replace(EVENT, occurred_at=occurred_at)) is expected
    assert bool(events.stored) is (expected is IngestionResult.ACCEPTED)


def test_only_rejected_events_are_logged_as_warnings(
    service: IngestionService, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        service.ingest(EVENT)
        service.ingest(EVENT)
        service.ingest(replace(EVENT, movement_id=MovementId("ghost")))

    assert [record.getMessage() for record in caplog.records] == [
        "sensor event e1 from j1/ghost: unknown_movement"
    ]


@pytest.mark.parametrize("field", ["max_clock_skew", "max_delay"])
def test_negative_limits_are_rejected(field: str) -> None:
    with pytest.raises(ValueError, match="must not be negative"):
        replace(POLICY, **{field: -TICK})
