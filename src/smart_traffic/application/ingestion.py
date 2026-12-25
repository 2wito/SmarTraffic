"""Use case: accept sensor events and keep unreliable ones out of the system."""

import logging
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from smart_traffic.application.errors import UnknownJunctionError
from smart_traffic.application.ports import Clock, JunctionRepository, SensorEventRepository
from smart_traffic.domain.errors import UnknownMovementError
from smart_traffic.domain.sensor_event import SensorEvent

logger = logging.getLogger(__name__)


class IngestionResult(StrEnum):
    """What happened to an event. Only ``ACCEPTED`` events were stored."""

    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    UNKNOWN_JUNCTION = "unknown_junction"
    UNKNOWN_MOVEMENT = "unknown_movement"
    FROM_THE_FUTURE = "from_the_future"
    TOO_LATE = "too_late"


@dataclass(frozen=True, slots=True)
class IngestionPolicy:
    """How far an event time may be from the current time.

    Attributes:
        max_clock_skew: How far ahead a sensor clock may run.
        max_delay: How late an event may arrive and still be useful.
    """

    max_clock_skew: timedelta = timedelta(seconds=2)
    max_delay: timedelta = timedelta(seconds=60)

    def __post_init__(self) -> None:
        if self.max_clock_skew < timedelta(0) or self.max_delay < timedelta(0):
            raise ValueError("ingestion limits must not be negative")


class IngestionService:
    """Validates sensor events against the configured junctions and stores them."""

    def __init__(
        self,
        junctions: JunctionRepository,
        events: SensorEventRepository,
        clock: Clock,
        policy: IngestionPolicy,
    ) -> None:
        self._junctions = junctions
        self._events = events
        self._clock = clock
        self._policy = policy

    def ingest(self, event: SensorEvent) -> IngestionResult:
        """Store the event if it is new, timely and from a known sensor.

        Bad events are an expected part of sensor traffic, so they are reported
        in the result instead of raised.
        """
        result = self._find_problem(event)
        if result is None:
            is_new = self._events.add(event)
            result = IngestionResult.ACCEPTED if is_new else IngestionResult.DUPLICATE
        self._log(event, result)
        return result

    def _find_problem(self, event: SensorEvent) -> IngestionResult | None:
        try:
            self._junctions.get(event.junction_id).get_movement(event.movement_id)
        except UnknownJunctionError:
            return IngestionResult.UNKNOWN_JUNCTION
        except UnknownMovementError:
            return IngestionResult.UNKNOWN_MOVEMENT

        age = self._clock.now() - event.occurred_at
        if age < -self._policy.max_clock_skew:
            return IngestionResult.FROM_THE_FUTURE
        if age > self._policy.max_delay:
            return IngestionResult.TOO_LATE
        return None

    @staticmethod
    def _log(event: SensorEvent, result: IngestionResult) -> None:
        is_routine = result in {IngestionResult.ACCEPTED, IngestionResult.DUPLICATE}
        logger.log(
            logging.DEBUG if is_routine else logging.WARNING,
            "sensor event %s from %s/%s: %s",
            event.event_id,
            event.junction_id,
            event.movement_id,
            result,
        )
