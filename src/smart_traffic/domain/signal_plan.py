"""How the green time of one cycle is shared between the phases."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Self

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import MovementId, PhaseId
from smart_traffic.domain.junction import Junction

MICROSECOND: Final = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True, init=False)
class SignalPlan:
    """The green time of every phase of a junction, repeated every cycle.

    Phases run in the order of the junction. Each green is followed by the
    clearance (yellow and all-red), in which no movement has a green light. An
    instance always respects the timing limits of its junction.
    """

    junction: Junction
    greens: tuple[timedelta, ...]

    def __init__(self, junction: Junction, greens: Mapping[PhaseId, timedelta]) -> None:
        if greens.keys() != {phase.phase_id for phase in junction.phases}:
            raise InvalidValueError("a plan must give a green time to every phase")
        ordered = tuple(greens[phase.phase_id] for phase in junction.phases)
        timing = junction.timing
        if not all(timing.min_green <= green <= timing.max_green for green in ordered):
            raise InvalidValueError(
                f"every green must be between {timing.min_green} and {timing.max_green}"
            )
        if sum(ordered, timedelta(0)) != junction.green_per_cycle:
            raise InvalidValueError(f"the greens must add up to {junction.green_per_cycle}")
        object.__setattr__(self, "junction", junction)
        object.__setattr__(self, "greens", ordered)

    @classmethod
    def with_equal_greens(cls, junction: Junction) -> Self:
        """Return the fixed-time plan that ignores the traffic."""
        share, remainder = divmod(junction.green_per_cycle // MICROSECOND, len(junction.phases))
        return cls(
            junction,
            {
                phase.phase_id: (share + (index < remainder)) * MICROSECOND
                for index, phase in enumerate(junction.phases)
            },
        )

    def green_movements(self, elapsed: timedelta) -> frozenset[MovementId]:
        """Return who has a green light, given the time since a cycle started."""
        position = elapsed % self.junction.timing.cycle
        for phase, green in zip(self.junction.phases, self.greens, strict=True):
            if position < green:
                return phase.movement_ids
            position -= green + self.junction.timing.clearance
            if position < timedelta(0):
                break
        return frozenset()
