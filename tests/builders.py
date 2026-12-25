"""Shorthand for building domain objects in tests."""

from smart_traffic.domain.signal import SignalTiming
from smart_traffic.simulator.demand import Demand


def timing(
    cycle: float = 120,
    min_green: float = 10,
    max_green: float = 60,
    yellow: float = 4,
    all_red: float = 1,
) -> SignalTiming:
    return SignalTiming.from_seconds(
        cycle=cycle, min_green=min_green, max_green=max_green, yellow=yellow, all_red=all_red
    )


def constant_demand(per_minute: float) -> Demand:
    return Demand(per_minute, per_minute)
