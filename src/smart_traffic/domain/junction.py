"""The junction aggregate: movements, phases and timing that fit together."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from itertools import combinations

from smart_traffic.domain.errors import (
    InvalidJunctionError,
    UnknownMovementError,
    UnknownPhaseError,
)
from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.movement import Movement
from smart_traffic.domain.signal import Phase, SignalTiming
from smart_traffic.domain.validation import require_text


@dataclass(frozen=True, slots=True, init=False)
class Junction:
    """A signalised junction whose configuration is safe and feasible.

    An instance can only exist if every movement is served by a phase, no phase
    gives green to conflicting movements, and the cycle can hold all phases.
    """

    junction_id: JunctionId
    name: str
    movements: tuple[Movement, ...]
    phases: tuple[Phase, ...]
    timing: SignalTiming

    def __init__(
        self,
        junction_id: JunctionId,
        name: str,
        movements: Iterable[Movement],
        phases: Iterable[Phase],
        timing: SignalTiming,
    ) -> None:
        object.__setattr__(self, "junction_id", junction_id)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "movements", tuple(movements))
        object.__setattr__(self, "phases", tuple(phases))
        object.__setattr__(self, "timing", timing)
        self._validate()

    @property
    def green_per_cycle(self) -> timedelta:
        """Green time left to share between the phases after all clearances."""
        return self.timing.cycle - len(self.phases) * self.timing.clearance

    def get_movement(self, movement_id: MovementId) -> Movement:
        """Return the movement, or raise ``UnknownMovementError``."""
        for movement in self.movements:
            if movement.movement_id == movement_id:
                return movement
        raise UnknownMovementError(self.junction_id, movement_id)

    def get_phase(self, phase_id: PhaseId) -> Phase:
        """Return the phase, or raise ``UnknownPhaseError``."""
        for phase in self.phases:
            if phase.phase_id == phase_id:
                return phase
        raise UnknownPhaseError(self.junction_id, phase_id)

    def _validate(self) -> None:
        require_text("junction_id", self.junction_id)
        require_text("name", self.name)
        self._require_unique_ids()
        self._require_every_movement_served()
        self._require_no_conflicting_greens()
        self._require_feasible_cycle()

    def _require_unique_ids(self) -> None:
        _reject_duplicates("movement", (a.movement_id for a in self.movements))
        _reject_duplicates("phase", (p.phase_id for p in self.phases))

    def _require_every_movement_served(self) -> None:
        known = {movement.movement_id for movement in self.movements}
        if not known:
            raise InvalidJunctionError("a junction must have at least one movement")
        served = {movement_id for phase in self.phases for movement_id in phase.movement_ids}
        if unknown := served - known:
            raise InvalidJunctionError(f"phases refer to unknown movements: {sorted(unknown)}")
        if unserved := known - served:
            raise InvalidJunctionError(f"movements never get a green light: {sorted(unserved)}")

    def _require_no_conflicting_greens(self) -> None:
        for phase in self.phases:
            served = [a for a in self.movements if a.movement_id in phase.movement_ids]
            for first, second in combinations(served, 2):
                if first.conflicts_with(second):
                    raise InvalidJunctionError(
                        f"phase {phase.phase_id!r} gives green to conflicting movements "
                        f"{first.movement_id!r} and {second.movement_id!r}"
                    )

    def _require_feasible_cycle(self) -> None:
        shortest = len(self.phases) * self.timing.min_green
        longest = len(self.phases) * self.timing.max_green
        if not shortest <= self.green_per_cycle <= longest:
            raise InvalidJunctionError(
                f"the cycle leaves {self.green_per_cycle} of green, but "
                f"{len(self.phases)} phases need between {shortest} and {longest}"
            )


def _reject_duplicates(kind: str, ids: Iterable[str]) -> None:
    duplicates = sorted(item for item, count in Counter(ids).items() if count > 1)
    if duplicates:
        raise InvalidJunctionError(f"duplicate {kind} ids: {duplicates}")
