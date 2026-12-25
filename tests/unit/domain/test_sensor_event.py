from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType

NOON_UTC = datetime(2026, 1, 1, 12, tzinfo=UTC)


def make_event(
    event_id: str = "e1",
    junction_id: str = "j1",
    movement_id: str = "north",
    occurred_at: datetime = NOON_UTC,
) -> SensorEvent:
    return SensorEvent(
        EventId(event_id),
        JunctionId(junction_id),
        MovementId(movement_id),
        SensorEventType.VEHICLE_ARRIVED,
        occurred_at,
    )


def test_time_is_normalised_to_utc() -> None:
    israel_winter = timezone(timedelta(hours=2))

    event = make_event(occurred_at=datetime(2026, 1, 1, 14, tzinfo=israel_winter))

    assert event.occurred_at.tzinfo is UTC
    assert event == make_event(occurred_at=NOON_UTC)


def test_time_without_a_zone_is_rejected() -> None:
    with pytest.raises(InvalidValueError, match="time zone"):
        make_event(occurred_at=datetime(2026, 1, 1, 12))  # noqa: DTZ001


@pytest.mark.parametrize("field", ["event_id", "junction_id", "movement_id"])
def test_blank_identifiers_are_rejected(field: str) -> None:
    blank: dict[str, Any] = {field: ""}

    with pytest.raises(InvalidValueError, match=field):
        make_event(**blank)


def test_unknown_event_type_is_rejected() -> None:
    with pytest.raises(ValueError, match="teleported"):
        SensorEventType("teleported")


def test_event_type_given_as_text_is_rejected_and_not_silently_ignored() -> None:
    with pytest.raises(InvalidValueError, match="event_type"):
        replace(make_event(), event_type="vehicle_arrived")  # type: ignore[arg-type]


def test_time_that_does_not_exist_in_utc_is_rejected() -> None:
    first_moment = datetime.min.replace(tzinfo=timezone(timedelta(hours=2)))

    with pytest.raises(InvalidValueError, match="out of range"):
        make_event(occurred_at=first_moment)


def test_repeated_hour_when_summer_time_ends_keeps_its_order() -> None:
    summer, winter = timezone(timedelta(hours=3)), timezone(timedelta(hours=2))
    before = make_event(occurred_at=datetime(2026, 10, 25, 1, 30, tzinfo=summer))
    after = make_event(occurred_at=datetime(2026, 10, 25, 1, 10, tzinfo=winter))

    assert before.occurred_at < after.occurred_at
