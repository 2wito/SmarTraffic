"""How the green time of one cycle is shared between the phases."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.validation import require_at_least, require_duration

MICROSECOND: Final = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True, init=False)
class SignalPlan:
    """The phases of one cycle, in order, with their green times.

    A plan may leave out phases. It always respects the green limits of the
    junction and never takes longer than its cycle.
    """

    greens: tuple[tuple[PhaseId, timedelta], ...]

    def __init__(self, junction: Junction, greens: Mapping[PhaseId, timedelta]) -> None:
        timing = junction.timing
        if not greens or not greens.keys() <= {phase.phase_id for phase in junction.phases}:
            raise InvalidValueError("a plan must consist of phases of its junction")
        if not all(timing.min_green <= green <= timing.max_green for green in greens.values()):
            raise InvalidValueError(
                f"every green must be between {timing.min_green} and {timing.max_green}"
            )
        length = sum(greens.values(), timedelta(0)) + len(greens) * timing.clearance
        if length > timing.cycle:
            raise InvalidValueError(f"the plan takes {length}, longer than a cycle")
        object.__setattr__(self, "greens", tuple(greens.items()))


@dataclass(frozen=True, slots=True)
class PhaseDemand:
    """What a phase needs in the next cycle.

    Attributes:
        load: Congestion of its busiest movement, used to share scarce time.
        useful_green: Green time after which nobody is expected to wait.
    """

    load: float
    useful_green: timedelta

    def __post_init__(self) -> None:
        require_at_least("load", self.load, 0)
        require_duration("useful_green", self.useful_green)


def fixed_plan(junction: Junction) -> SignalPlan:
    """Return the plan that ignores the traffic: equal greens that fill the cycle."""
    share, remainder = divmod(junction.green_per_cycle // MICROSECOND, len(junction.phases))
    return SignalPlan(
        junction,
        {
            phase.phase_id: (share + (index < remainder)) * MICROSECOND
            for index, phase in enumerate(junction.phases)
        },
    )


def demand_plan(junction: Junction, demand: Mapping[PhaseId, PhaseDemand]) -> SignalPlan:
    """Share the cycle between the given phases according to their demand.

    Every phase first gets the minimum green. The rest is shared in proportion to
    the load, but no phase gets more than it can use. Time that nobody can use
    makes the cycle shorter, so that everyone waits less.
    """
    timing = junction.timing
    fixed_time = len(demand) * (timing.min_green + timing.clearance)
    spare = (timing.cycle - fixed_time) / MICROSECOND
    room = {
        phase_id: max(min(item.useful_green, timing.max_green) - timing.min_green, timedelta(0))
        / MICROSECOND
        for phase_id, item in demand.items()
    }
    extra = _share(spare, {phase_id: item.load for phase_id, item in demand.items()}, room)
    return SignalPlan(
        junction,
        {phase_id: timing.min_green + int(extra[phase_id]) * MICROSECOND for phase_id in demand},
    )


def _share(
    amount: float, weights: Mapping[PhaseId, float], room: Mapping[PhaseId, float]
) -> dict[PhaseId, float]:
    """Share an amount by weight. What does not fit in one is offered to the others."""
    shares = dict.fromkeys(weights, 0.0)
    open_ids = {item for item in weights if weights[item] > 0 and room[item] > 0}
    while open_ids:
        total_weight = sum(weights[item] for item in open_ids)
        offers = {item: amount * weights[item] / total_weight for item in open_ids}
        full = {item for item in open_ids if offers[item] >= room[item]}
        if not full:
            shares.update(offers)
            break
        for item in full:
            shares[item] = room[item]
            amount -= room[item]
        open_ids -= full
    return shares
