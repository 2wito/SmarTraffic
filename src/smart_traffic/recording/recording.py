"""What the detectors and the lights of a junction did, in whole seconds."""

import gzip
import json
from bisect import bisect_left
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random
from typing import Final, Self

from smart_traffic.domain.identifiers import MovementId

SECOND: Final = timedelta(seconds=1)
WEEK: Final = timedelta(weeks=1)
ANY_MONDAY: Final = datetime(2024, 1, 1, tzinfo=UTC)

type Interval = tuple[int, int]


class InvalidRecordingError(Exception):
    """The file is not a recording, or it is damaged."""


@dataclass(frozen=True, slots=True)
class Recording:
    """Numbers are seconds since ``started_at``. Intervals exclude their end.

    Attributes:
        started_at: First moment, as the clock at the junction showed it.
        seconds: Length of the recording.
        arrivals: When vehicles reached the stop line of a movement, in order.
        greens: When the lights of a movement were green, in order.
        disturbed: When trams or a light out of service make a comparison unfair.
    """

    started_at: datetime
    seconds: int
    arrivals: Mapping[MovementId, tuple[int, ...]]
    greens: Mapping[MovementId, tuple[Interval, ...]]
    disturbed: tuple[Interval, ...]

    def save(self, path: Path) -> None:
        """Write a compact file."""
        data = asdict(self) | {"started_at": self.started_at.isoformat()}
        with gzip.open(path, "wt", encoding="utf-8") as file:
            json.dump(data, file)

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a file that ``save`` wrote."""
        try:
            with gzip.open(path, "rt", encoding="utf-8") as file:
                data = json.load(file)
            return cls(
                started_at=datetime.fromisoformat(data["started_at"]),
                seconds=data["seconds"],
                arrivals={MovementId(name): tuple(at) for name, at in data["arrivals"].items()},
                greens={MovementId(name): _intervals(at) for name, at in data["greens"].items()},
                disturbed=_intervals(data["disturbed"]),
            )
        except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError) as error:
            raise InvalidRecordingError(f"{path} is not a recording: {error}") from error


def _intervals(pairs: Iterable[Iterable[int]]) -> tuple[Interval, ...]:
    return tuple((start, end) for start, end in pairs)


@dataclass(frozen=True, slots=True)
class RecordedDemand:
    """Vehicles arrive exactly when they did in the recording.

    Attributes:
        arrivals: Seconds since the start of the recording.
        begins_at: Second of the recording at which the simulation starts.
    """

    arrivals: tuple[int, ...]
    begins_at: int

    def next_arrival(self, after: timedelta, random: Random) -> timedelta:
        """Return the time of the next vehicle."""
        del random
        index = bisect_left(self.arrivals, self.begins_at + after // SECOND + 1)
        if index == len(self.arrivals):
            return timedelta.max
        return (self.arrivals[index] - self.begins_at) * SECOND


@dataclass(frozen=True, slots=True)
class WeeklyDemand:
    """Repeats the whole weeks of a recording for ever.

    The vehicles arrive at the weekday and the time of day at which they were recorded,
    so a city that starts again continues at the right place.
    """

    arrivals: tuple[int, ...]
    recorded_from: datetime
    recorded_seconds: int
    simulated_from: datetime

    def next_arrival(self, after: timedelta, random: Random) -> timedelta:
        """Return the time of the next vehicle."""
        del random
        monday = self.recorded_from.replace(hour=0, minute=0, second=0, microsecond=0)
        monday += timedelta(days=-monday.weekday() % 7)
        if monday < self.recorded_from:
            monday += WEEK
        first = (monday - self.recorded_from) // SECOND
        length = (self.recorded_seconds - first) // (WEEK // SECOND) * (WEEK // SECOND)
        low, high = (bisect_left(self.arrivals, first + at) for at in (0, length))
        if length <= 0 or low == high:
            return timedelta.max
        now = (self.simulated_from + after - ANY_MONDAY) // SECOND + 1
        rounds, position = divmod(now, length)
        index = bisect_left(self.arrivals, first + position, low, high)
        if index == high:
            rounds, index = rounds + 1, low
        arrival = rounds * length + self.arrivals[index] - first
        return ANY_MONDAY + arrival * SECOND - self.simulated_from
