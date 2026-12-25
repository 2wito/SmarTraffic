"""How many vehicles want to use a movement, and when they arrive."""

import math
from dataclasses import dataclass
from datetime import timedelta
from random import Random

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.validation import require_at_least, require_duration

ONE_MINUTE = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class Demand:
    """An arrival rate that rises from quiet to peak and back, like a rush hour.

    Attributes:
        quiet_per_minute: Lowest arrival rate.
        peak_per_minute: Highest arrival rate, reached in the middle of the period.
        period: Time from one quiet moment to the next.
    """

    quiet_per_minute: float
    peak_per_minute: float
    period: timedelta = timedelta(minutes=20)

    def __post_init__(self) -> None:
        require_at_least("quiet_per_minute", self.quiet_per_minute, 0)
        require_at_least("peak_per_minute", self.peak_per_minute, self.quiet_per_minute)
        require_duration("period", self.period, ONE_MINUTE)

    def rate_at(self, elapsed: timedelta) -> float:
        """Return the arrival rate per minute at a time since the start."""
        height = (1 - math.cos(2 * math.pi * (elapsed / self.period))) / 2
        return self.quiet_per_minute + (self.peak_per_minute - self.quiet_per_minute) * height

    def next_arrival(self, after: timedelta, random: Random) -> timedelta:
        """Return the time of the next vehicle of a Poisson process.

        Candidates are drawn at the peak rate and accepted in proportion to the
        current rate, which gives the exact distribution for a changing rate.
        """
        if self.peak_per_minute == 0:
            return timedelta.max
        moment = after
        while True:
            moment += random.expovariate(self.peak_per_minute) * ONE_MINUTE
            if random.random() * self.peak_per_minute < self.rate_at(moment):
                return moment


def constant_demand(per_minute: float) -> Demand:
    """Return a demand that does not change over time."""
    if per_minute < 0:
        raise InvalidValueError(f"per_minute must not be negative, got {per_minute}")
    return Demand(per_minute, per_minute)
