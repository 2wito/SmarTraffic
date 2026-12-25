"""The vehicles waiting in one movement, reconstructed from sensor events."""

from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType

type GreenTimes = Sequence[tuple[datetime, datetime]]
"""Start and end of every green light of a movement, oldest first."""


@dataclass(frozen=True, slots=True)
class QueueRules:
    """How to correct a queue for vehicles that the sensors missed.

    A missed departure leaves a vehicle in the queue that no longer exists. When a
    green light has let vehicles through and then nobody leaves for a while, the lane
    must be empty, so what is still counted can be dropped. If many vehicles are still
    counted, a blocked road is more likely than that many mistakes, and they are kept.

    Attributes:
        forget_after: Longest wait that is still believable.
        empty_after: Time without a departure on green that proves an empty lane. It
            must be clearly longer than the gap between two leaving vehicles.
        most_mistakes: Number of missed departures that is always believable.
        mistake_share: Share of the passed vehicles that may have been missed.
    """

    forget_after: timedelta = timedelta(hours=1)
    empty_after: timedelta = timedelta(seconds=6)
    most_mistakes: int = 3
    mistake_share: float = 0.2

    def __post_init__(self) -> None:
        if min(self.forget_after, self.empty_after) <= timedelta(0):
            raise InvalidValueError("the times of the queue rules must be positive")
        if self.most_mistakes < 0 or not 0 <= self.mistake_share <= 1:
            raise InvalidValueError("the believable mistakes are out of range")


@dataclass(frozen=True, slots=True)
class VehicleQueue:
    """The waiting vehicles, and when the movement last moved.

    Attributes:
        arrivals: Arrival times of the waiting vehicles, oldest first.
        last_departure: Latest time at which a vehicle left, if known.
        passed: Departures since the lane was last known to be empty.
        stayed_on_green: Whether so many vehicles did not use the last moving green
            that they must be real. Settled once, until a vehicle leaves again.
    """

    arrivals: tuple[datetime, ...] = ()
    last_departure: datetime | None = None
    passed: int = 0
    stayed_on_green: bool = False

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
        self,
        events: Iterable[SensorEvent],
        until: datetime,
        rules: QueueRules,
        greens: GreenTimes = (),
    ) -> "VehicleQueue":
        """Return the queue at ``until``, after the given events of this movement.

        Vehicles leave in the order they arrived. A departure from an empty queue is
        ignored, because its arrival was missed.

        Args:
            events: Events ordered by time, none later than ``until``.
            until: Time of the returned queue.
            rules: How to correct the queue for missed vehicles.
            greens: Green lights of the movement, as far as they are known.
        """
        replay = _Replay(self, rules, greens)
        for event in events:
            replay.pass_time(event.occurred_at)
            if event.event_type is SensorEventType.VEHICLE_ARRIVED:
                replay.waiting.append(event.occurred_at)
            elif event.event_type is SensorEventType.VEHICLE_DEPARTED:
                replay.depart(event.occurred_at)
        replay.pass_time(until)
        return VehicleQueue(
            tuple(replay.waiting), replay.last_departure, replay.passed, replay.stayed_on_green
        )


class _Replay:
    """The changing state while events are replayed."""

    def __init__(self, start: VehicleQueue, rules: QueueRules, greens: GreenTimes) -> None:
        self.waiting = deque(start.arrivals)
        self.last_departure = start.last_departure
        self.passed = start.passed
        self.stayed_on_green = start.stayed_on_green
        self._rules = rules
        self._greens = greens

    def depart(self, moment: datetime) -> None:
        self.last_departure = moment
        self.stayed_on_green = False
        self.passed += 1
        if self.waiting:
            self.waiting.popleft()
        if not self.waiting:
            self.passed = 0

    def pass_time(self, until: datetime) -> None:
        self._drop_proven_mistakes(until)
        self._forget_before(until)

    def _forget_before(self, now: datetime) -> None:
        while self.waiting and self.waiting[0] < now - self._rules.forget_after:
            self.waiting.popleft()

    def _drop_proven_mistakes(self, until: datetime) -> None:
        """Judge the queue at the moment of the proof, whenever this is called."""
        green_ends = self._end_of_moving_green()
        if green_ends is None or self.last_departure is None:
            return
        while self.waiting and not self.stayed_on_green:
            quiet_since = max(self.last_departure, self.waiting[0])
            proven_at = quiet_since + self._rules.empty_after
            if proven_at > min(until, green_ends):
                return
            self._forget_before(proven_at)
            stale = sum(arrival <= quiet_since for arrival in self.waiting)
            believable = max(self._rules.most_mistakes, self.passed * self._rules.mistake_share)
            if stale > believable:
                self.stayed_on_green = True
                return
            for _ in range(stale):
                self.waiting.popleft()
            self.passed = 0

    def _end_of_moving_green(self) -> datetime | None:
        """Return the end of the green in which the last vehicle left, if there is one."""
        if self.last_departure is None:
            return None
        for start, end in reversed(self._greens):
            if start <= self.last_departure:
                return end
        return None
