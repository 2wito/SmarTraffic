"""Congestion measurements, and the 1 to 10 score derived from them."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Self

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.validation import (
    require_at_least,
    require_aware,
    require_duration,
    require_whole_number,
)

MIN_SCORE: Final = 1.0
MAX_SCORE: Final = 10.0
MODERATE_FROM: Final = 4.0
HEAVY_FROM: Final = 7.0


@dataclass(frozen=True, slots=True, order=True)
class CongestionScore:
    """A congestion score, from 1 (empty) to 10 (at or above capacity)."""

    value: float

    def __post_init__(self) -> None:
        if not MIN_SCORE <= self.value <= MAX_SCORE:
            raise InvalidValueError(
                f"score must be between {MIN_SCORE} and {MAX_SCORE}, got {self.value}"
            )

    @classmethod
    def from_load(cls, load: float) -> Self:
        """Convert a load, where 0 is empty and 1 is full, into a score.

        A load above 1 means demand beyond capacity and saturates at 10.
        """
        require_at_least("load", load, 0)
        return cls(MIN_SCORE + (MAX_SCORE - MIN_SCORE) * min(load, 1.0))

    @property
    def rounded(self) -> float:
        """The score with one decimal, as people see it."""
        return round(self.value, 1)

    @property
    def level(self) -> "CongestionLevel":
        """The meaning of the score. Based on the rounded score, so both agree."""
        if self.rounded >= HEAVY_FROM:
            return CongestionLevel.HEAVY
        if self.rounded >= MODERATE_FROM:
            return CongestionLevel.MODERATE
        return CongestionLevel.LIGHT

    def __str__(self) -> str:
        return f"{self.rounded:.1f}"


class CongestionLevel(StrEnum):
    """A congestion score in words."""

    LIGHT = "light"
    MODERATE = "moderate"
    HEAVY = "heavy"


@dataclass(frozen=True, slots=True)
class TrafficMeasurement:
    """What is happening in one movement at one moment."""

    queue_length: int
    longest_wait: timedelta
    flow_per_minute: float

    def __post_init__(self) -> None:
        require_whole_number("queue_length", self.queue_length, 0)
        require_duration("longest_wait", self.longest_wait)
        require_at_least("flow_per_minute", self.flow_per_minute, 0)


@dataclass(frozen=True, slots=True)
class MovementCongestion:
    """The congestion of one movement, with the measurement that explains it."""

    movement_id: MovementId
    measurement: TrafficMeasurement
    load: float

    def __post_init__(self) -> None:
        require_at_least("load", self.load, 0)

    @property
    def score(self) -> CongestionScore:
        """The load on the 1 to 10 scale."""
        return CongestionScore.from_load(self.load)


@dataclass(frozen=True, slots=True)
class JunctionCongestion:
    """The congestion of a junction and of each of its movements."""

    junction_id: JunctionId
    measured_at: datetime
    load: float
    movements: tuple[MovementCongestion, ...]

    def __post_init__(self) -> None:
        require_aware("measured_at", self.measured_at)
        require_at_least("load", self.load, 0)

    @property
    def score(self) -> CongestionScore:
        """The load on the 1 to 10 scale."""
        return CongestionScore.from_load(self.load)

    @property
    def by_priority(self) -> tuple[MovementCongestion, ...]:
        """Movements ordered by need: highest load first, then longest wait."""
        return tuple(
            sorted(
                self.movements,
                key=lambda movement: (movement.load, movement.measurement.longest_wait),
                reverse=True,
            )
        )
