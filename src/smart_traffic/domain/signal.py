"""Signal phases and the timing limits that every signal plan must respect."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Self

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import MovementId, PhaseId
from smart_traffic.domain.validation import require_duration, require_text, to_duration

SHORTEST_GREEN: Final = timedelta(seconds=1)
SHORTEST_YELLOW: Final = timedelta(seconds=3)
SHORTEST_ALL_RED: Final = timedelta(seconds=1)
LONGEST_CYCLE: Final = timedelta(minutes=10)


@dataclass(frozen=True, slots=True, init=False)
class Phase:
    """A group of movements that receive a green light together."""

    phase_id: PhaseId
    movement_ids: frozenset[MovementId]

    def __init__(self, phase_id: PhaseId, movement_ids: Iterable[MovementId]) -> None:
        require_text("phase_id", phase_id)
        served = frozenset(movement_ids)
        if not served:
            raise InvalidValueError(f"phase {phase_id!r} must serve at least one movement")
        object.__setattr__(self, "phase_id", phase_id)
        object.__setattr__(self, "movement_ids", served)


@dataclass(frozen=True, slots=True)
class SignalTiming:
    """Timing limits of a junction.

    Durations are ``timedelta``, so fractions of a second add up exactly.
    ``min_green`` is guaranteed to every phase in every cycle, which is what
    prevents a quiet movement from being starved by a busy one.
    """

    cycle: timedelta
    min_green: timedelta
    max_green: timedelta
    yellow: timedelta
    all_red: timedelta

    def __post_init__(self) -> None:
        for name, minimum in (
            ("cycle", SHORTEST_GREEN),
            ("min_green", SHORTEST_GREEN),
            ("max_green", SHORTEST_GREEN),
            ("yellow", SHORTEST_YELLOW),
            ("all_red", SHORTEST_ALL_RED),
        ):
            require_duration(name, getattr(self, name), minimum, LONGEST_CYCLE)
        if self.max_green < self.min_green:
            raise InvalidValueError("max_green must not be below min_green")

    @classmethod
    def from_seconds(
        cls, *, cycle: float, min_green: float, max_green: float, yellow: float, all_red: float
    ) -> Self:
        """Build from numbers of seconds, which may have a fraction."""
        return cls(
            cycle=to_duration("cycle", cycle),
            min_green=to_duration("min_green", min_green),
            max_green=to_duration("max_green", max_green),
            yellow=to_duration("yellow", yellow),
            all_red=to_duration("all_red", all_red),
        )

    @property
    def clearance(self) -> timedelta:
        """Time after each green in which no new vehicle may enter."""
        return self.yellow + self.all_red
