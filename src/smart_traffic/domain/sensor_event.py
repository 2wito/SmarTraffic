"""An observation reported by a junction sensor."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.validation import require_aware, require_member, require_text


class SensorEventType(StrEnum):
    """What the sensor observed."""

    VEHICLE_ARRIVED = "vehicle_arrived"
    VEHICLE_DEPARTED = "vehicle_departed"
    PEDESTRIAN_REQUESTED = "pedestrian_requested"
    EMERGENCY_VEHICLE_DETECTED = "emergency_vehicle_detected"


@dataclass(frozen=True, slots=True)
class SensorEvent:
    """An immutable sensor observation.

    ``event_id`` is assigned by the sensor, so that a repeated delivery of the
    same event can be recognised. ``occurred_at`` is always stored in UTC.
    """

    event_id: EventId
    junction_id: JunctionId
    movement_id: MovementId
    event_type: SensorEventType
    occurred_at: datetime

    def __post_init__(self) -> None:
        require_text("event_id", self.event_id)
        require_text("junction_id", self.junction_id)
        require_text("movement_id", self.movement_id)
        require_member("event_type", self.event_type, SensorEventType)
        require_aware("occurred_at", self.occurred_at)
        try:
            in_utc = self.occurred_at.astimezone(UTC)
        except OverflowError as error:
            raise InvalidValueError(f"occurred_at is out of range: {self.occurred_at}") from error
        object.__setattr__(self, "occurred_at", in_utc)
