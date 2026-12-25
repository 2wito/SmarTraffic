"""Sensor events as text."""

import json
from datetime import datetime

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType

FIELDS = {"event_id", "junction_id", "movement_id", "event_type", "occurred_at"}


def encode(event: SensorEvent) -> str:
    """Return the event as JSON."""
    return json.dumps(
        {
            "event_id": event.event_id,
            "junction_id": event.junction_id,
            "movement_id": event.movement_id,
            "event_type": event.event_type,
            "occurred_at": event.occurred_at.isoformat(),
        }
    )


def decode(text: str) -> SensorEvent:
    """Return the event, or raise ``InvalidValueError`` if it is not one."""
    try:
        data = json.loads(text)
        if not isinstance(data, dict) or data.keys() != FIELDS:
            raise InvalidValueError("the fields are not those of a sensor event")
        return SensorEvent(
            event_id=EventId(data["event_id"]),
            junction_id=JunctionId(data["junction_id"]),
            movement_id=MovementId(data["movement_id"]),
            event_type=SensorEventType(data["event_type"]),
            occurred_at=datetime.fromisoformat(data["occurred_at"]),
        )
    except (ValueError, TypeError, RecursionError) as error:
        raise InvalidValueError(f"not a sensor event: {error}") from error
