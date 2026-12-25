"""The traffic light of a junction, which refuses every unsafe change."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from smart_traffic.domain.errors import DomainError, InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.signal import SignalTiming
from smart_traffic.domain.validation import require_aware, require_member

# A green may be held for an emergency vehicle, but never for longer than this.
LONGEST_HELD_GREEN_FACTOR: Final = 2


class UnsafeSignalError(DomainError):
    """The control asked for a change that could cause an accident."""


class Light(StrEnum):
    """What the drivers of the current phase see. All others see red."""

    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"


class SignalMode(StrEnum):
    """Why a phase received its green light."""

    ADAPTIVE = "adaptive"
    FIXED = "fixed"
    EMERGENCY = "emergency"
    GREEN_WAVE = "green_wave"


@dataclass(frozen=True, slots=True)
class GreenPeriod:
    """One green light, from start to end."""

    junction_id: JunctionId
    phase_id: PhaseId
    started_at: datetime
    ends_at: datetime
    mode: SignalMode

    def __post_init__(self) -> None:
        require_aware("started_at", self.started_at)
        require_aware("ends_at", self.ends_at)
        require_member("mode", self.mode, SignalMode)
        if self.ends_at <= self.started_at:
            raise InvalidValueError("a green light must end after it starts")

    def light_at(self, now: datetime, timing: SignalTiming) -> Light:
        """Return the light of the phase, given that nothing follows it yet."""
        if now < self.ends_at:
            return Light.GREEN
        if now < self.ends_at + timing.yellow:
            return Light.YELLOW
        return Light.RED


class JunctionSignal:
    """The only way to change the lights of a junction.

    Whatever the control decides, a phase cannot start before the previous one
    went through yellow and all-red, and no green is shorter than the minimum.
    """

    def __init__(self, junction: Junction, current: GreenPeriod | None = None) -> None:
        if current is not None and current.junction_id != junction.junction_id:
            raise InvalidValueError("the green light belongs to another junction")
        self.junction = junction
        self._phases = {phase.phase_id: phase for phase in junction.phases}
        self.current = current

    def green_movements(self, now: datetime) -> frozenset[MovementId]:
        """Return the movements that may drive now."""
        current = self.current
        if current is None or current.light_at(now, self.junction.timing) is not Light.GREEN:
            return frozenset()
        return self.junction.get_phase(current.phase_id).movement_ids

    def is_clear(self, now: datetime) -> bool:
        """Return whether yellow and all-red are over, so that a phase may start."""
        return self.current is None or now >= self.current.ends_at + self.junction.timing.clearance

    def start_green(
        self, phase_id: PhaseId, duration: timedelta, mode: SignalMode, now: datetime
    ) -> None:
        """Give a green light to a phase."""
        timing = self.junction.timing
        if phase_id not in self._phases:
            raise UnsafeSignalError(f"unknown phase {phase_id!r}")
        if not self.is_clear(now):
            raise UnsafeSignalError("the previous phase has not cleared the junction yet")
        if not timing.min_green <= duration <= timing.max_green:
            raise UnsafeSignalError(f"a green of {duration} is outside the limits")
        self.current = GreenPeriod(self.junction.junction_id, phase_id, now, now + duration, mode)

    def shorten_green(self, now: datetime) -> None:
        """End the current green as soon as its minimum has passed."""
        if self.current is None or now >= self.current.ends_at:
            return
        earliest = max(now, self.current.started_at + self.junction.timing.min_green)
        self.current = replace(self.current, ends_at=min(self.current.ends_at, earliest))

    def hold_green(self, until: datetime, mode: SignalMode, now: datetime) -> None:
        """Keep the current green at least until the given time, within a limit."""
        if self.current is None or now >= self.current.ends_at:
            raise UnsafeSignalError("only a green light can be held")
        limit = LONGEST_HELD_GREEN_FACTOR * self.junction.timing.max_green
        latest = min(until, self.current.started_at + limit)
        self.current = replace(self.current, ends_at=max(self.current.ends_at, latest), mode=mode)

    def follow_clock_set_back(self, now: datetime) -> None:
        """Let the current green start now if the clock says it is in the future."""
        if self.current is not None and now < self.current.started_at:
            duration = self.current.ends_at - self.current.started_at
            self.current = replace(self.current, started_at=now, ends_at=now + duration)
