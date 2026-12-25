"""Shorthand for building domain objects in tests."""

from smart_traffic.domain.signal import SignalTiming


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
