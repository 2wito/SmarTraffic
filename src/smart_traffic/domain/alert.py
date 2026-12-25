"""Alerts about vehicles that wait far longer than the signals can explain."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.signal import SignalTiming
from smart_traffic.domain.validation import (
    require_aware,
    require_duration,
    require_member,
    require_text,
)
from smart_traffic.domain.vehicle_queue import VehicleQueue

# A long wait must drop below this share of the limit before its alert is closed,
# so that a wait close to the limit does not open and close alerts repeatedly.
LONG_WAIT_CLEARED_RATIO: Final = 0.8


class AlertKind(StrEnum):
    """What the long wait suggests."""

    POSSIBLE_INCIDENT = "possible_incident"
    """Vehicles wait and none leaves: an accident, a stuck vehicle or a bad sensor."""

    LONG_WAIT = "long_wait"
    """Vehicles do leave, but the queue is too long to clear in time."""


@dataclass(frozen=True, slots=True)
class Alert:
    """An abnormal wait in one movement.

    Attributes:
        junction_id: Junction where it happens.
        movement_id: Movement where it happens.
        kind: What the wait suggests.
        started_at: When the abnormal wait began, which is before it was detected.
        detected_at: When the system raised the alert.
    """

    junction_id: JunctionId
    movement_id: MovementId
    kind: AlertKind
    started_at: datetime
    detected_at: datetime

    def __post_init__(self) -> None:
        require_text("junction_id", self.junction_id)
        require_text("movement_id", self.movement_id)
        require_member("kind", self.kind, AlertKind)
        require_aware("started_at", self.started_at)
        require_aware("detected_at", self.detected_at)
        if self.detected_at < self.started_at:
            raise InvalidValueError("an alert cannot be detected before it started")


@dataclass(frozen=True, slots=True)
class AlertRule:
    """Decides when a wait is abnormal.

    Attributes:
        shortest_limit: Waits below this never raise an alert.
        cycles: Number of full signal cycles that must also have passed. Two cycles
            always include a complete green light, so a red light is ruled out.
    """

    shortest_limit: timedelta = timedelta(minutes=5)
    cycles: int = 2

    def __post_init__(self) -> None:
        require_duration("shortest_limit", self.shortest_limit)
        if self.cycles < 2:  # noqa: PLR2004
            raise InvalidValueError(f"cycles must be at least 2, got {self.cycles}")

    def limit(self, timing: SignalTiming) -> timedelta:
        """Return the wait from which an alert is raised."""
        return max(self.shortest_limit, self.cycles * timing.cycle)

    def evaluate(
        self,
        location: tuple[JunctionId, MovementId],
        queue: VehicleQueue,
        active: Alert | None,
        limit: timedelta,
        now: datetime,
    ) -> Alert | None:
        """Return the alert that should be active now, or ``None``.

        A possible incident stays active until a vehicle leaves, even if the
        waiting vehicles are no longer counted.
        """
        is_incident = active is not None and active.kind is AlertKind.POSSIBLE_INCIDENT
        if active is not None and is_incident and not queue.has_moved_since(active.started_at):
            return active

        blocked_since = queue.blocked_since
        if blocked_since is None:
            return None
        if now - blocked_since >= limit:
            return Alert(*location, AlertKind.POSSIBLE_INCIDENT, blocked_since, now)

        wait = queue.longest_wait(now)
        if active is not None and not is_incident and wait >= limit * LONG_WAIT_CLEARED_RATIO:
            return active
        if wait >= limit:
            return Alert(*location, AlertKind.LONG_WAIT, queue.arrivals[0], now)
        return None
