"""The vehicles waiting in one movement, reconstructed from sensor events."""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType


@dataclass(frozen=True, slots=True)
class VehicleQueue:
    """The waiting vehicles, and when the movement last moved.

    Attributes:
        arrivals: Arrival times of the waiting vehicles, oldest first.
        last_departure: Latest time at which a vehicle left, if known.
    """

    arrivals: tuple[datetime, ...] = ()
    last_departure: datetime | None = None

    def __len__(self) -> int:
        return len(self.arrivals)

    @property
    def blocked_since(self) -> datetime | None:
        """Time since which vehicles wait and none has left, or ``None`` if empty."""
        if not self.arrivals:
            return None
        return max(self.arrivals[0], self.last_departure or self.arrivals[0])

    def has_moved_since(self, moment: datetime) -> bool:
        """Return whether a vehicle left after the given time."""
        return self.last_departure is not None and self.last_departure > moment

    def longest_wait(self, now: datetime) -> timedelta:
        """Return how long the first vehicle has waited, or zero if none waits.

        A system clock that was set back never produces a negative wait.
        """
        if not self.arrivals:
            return timedelta(0)
        return max(now - self.arrivals[0], timedelta(0))

    def replay(
        self, events: Iterable[SensorEvent], until: datetime, forget_after: timedelta
    ) -> "VehicleQueue":
        """Return the queue at ``until``, after the given events of this movement.

        Vehicles leave in the order they arrived. Sensors miss vehicles, so:

        - A departure from an empty queue is ignored.
        - A vehicle that waited longer than ``forget_after`` is assumed to have
          left unnoticed.

        Args:
            events: Events ordered by time, none later than ``until``.
            until: Time of the returned queue.
            forget_after: Longest wait that is still believable.
        """
        waiting = deque(self.arrivals)
        last_departure = self.last_departure
        for event in events:
            _forget_before(waiting, event.occurred_at - forget_after)
            if event.event_type is SensorEventType.VEHICLE_ARRIVED:
                waiting.append(event.occurred_at)
            elif event.event_type is SensorEventType.VEHICLE_DEPARTED:
                last_departure = event.occurred_at
                if waiting:
                    waiting.popleft()
        _forget_before(waiting, until - forget_after)
        return VehicleQueue(tuple(waiting), last_departure)


def _forget_before(waiting: deque[datetime], oldest_believable: datetime) -> None:
    while waiting and waiting[0] < oldest_believable:
        waiting.popleft()
