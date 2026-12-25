import json
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.infrastructure.messaging.codec import decode, encode
from smart_traffic.infrastructure.messaging.outbox import Outbox
from smart_traffic.infrastructure.messaging.sqs import LARGEST_BATCH, QueueUnavailableError

NOON = datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=UTC)
EVENT = SensorEvent(
    EventId("e1"),
    JunctionId("צומת"),
    MovementId("north_left"),
    SensorEventType.VEHICLE_ARRIVED,
    NOON,
)


@given(moment=st.datetimes(timezones=st.just(UTC)), kind=st.sampled_from(SensorEventType))
def test_event_survives_the_journey_exactly(moment: datetime, kind: SensorEventType) -> None:
    event = SensorEvent(EVENT.event_id, EVENT.junction_id, EVENT.movement_id, kind, moment)

    assert decode(encode(event)) == event


def test_time_of_another_zone_is_understood() -> None:
    local = json.loads(encode(EVENT)) | {
        "occurred_at": NOON.astimezone(timezone(timedelta(hours=2))).isoformat()
    }

    assert decode(json.dumps(local)) == EVENT


@pytest.mark.parametrize(
    "change",
    [
        {"event_id": ""},
        {"event_id": 7},
        {"junction_id": None},
        {"event_type": "flying_car"},
        {"event_type": ["vehicle_arrived"]},
        {"occurred_at": "2026-01-01T12:00:00"},
        {"occurred_at": "yesterday"},
        {"occurred_at": 1767268800},
        {"extra": 1},
    ],
)
def test_message_with_a_wrong_field_is_refused(change: dict[str, object]) -> None:
    with pytest.raises(InvalidValueError):
        decode(json.dumps(json.loads(encode(EVENT)) | change))


@pytest.mark.parametrize("text", ["", "null", "[]", "{}", "1", "NaN", "[" * 100_000])
def test_text_that_is_not_an_event_is_refused(text: str) -> None:
    with pytest.raises(InvalidValueError):
        decode(text)


@given(st.text())
def test_any_text_is_either_understood_or_refused(text: str) -> None:
    with pytest.raises(InvalidValueError):
        decode(text)


def events(count: int) -> list[SensorEvent]:
    return [
        SensorEvent(
            EventId(str(number)), EVENT.junction_id, EVENT.movement_id, EVENT.event_type, NOON
        )
        for number in range(count)
    ]


class UnreliablePublisher:
    """Fails completely at first, and then refuses the first event of every batch once."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.sent: list[SensorEvent] = []
        self.refused: set[SensorEvent] = set()
        self.largest = 0

    def publish(self, batch: Sequence[SensorEvent]) -> Sequence[SensorEvent]:
        self.largest = max(self.largest, len(batch))
        if self.failures > 0:
            self.failures -= 1
            raise QueueUnavailableError("down")
        refused = [batch[0]] if batch[0] not in self.refused else []
        self.refused.update(refused)
        self.sent += [event for event in batch if event not in refused]
        return refused


def test_outbox_keeps_events_until_the_queue_accepts_them() -> None:
    publisher, expected = UnreliablePublisher(failures=3), events(35)

    with Outbox(publisher, retry_seconds=0.01) as outbox:
        outbox.put(expected[:20])
        outbox.put(expected[20:])

    assert sorted(publisher.sent, key=lambda event: int(event.event_id)) == expected
    assert publisher.largest == LARGEST_BATCH


def test_outbox_does_not_slow_down_its_user() -> None:
    class Slow:
        def publish(self, _: Sequence[SensorEvent]) -> Sequence[SensorEvent]:
            time.sleep(0.3)
            return []

    with Outbox(Slow()) as outbox:
        started = time.monotonic()
        outbox.put(events(5))
        assert time.monotonic() - started < 0.1


def test_outbox_gives_up_when_the_queue_stays_down(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("smart_traffic.infrastructure.messaging.outbox.FLUSH_SECONDS", 0.1)

    with Outbox(UnreliablePublisher(failures=10**9), retry_seconds=0.01) as outbox:
        outbox.put(events(3))

    assert "not sent" in caplog.text
