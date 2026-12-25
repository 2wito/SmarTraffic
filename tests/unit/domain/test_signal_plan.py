import math
from collections.abc import Callable
from datetime import timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.builders import timing

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.signal import Phase
from smart_traffic.domain.signal_plan import PhaseDemand, SignalPlan, demand_plan, fixed_plan

NORTH = Movement(MovementId("n"), Direction.NORTH, Turn.STRAIGHT_OR_RIGHT, 20, 12)
EAST = Movement(MovementId("e"), Direction.EAST, Turn.STRAIGHT_OR_RIGHT, 20, 12)
PHASES = [Phase(PhaseId("n"), [NORTH.movement_id]), Phase(PhaseId("e"), [EAST.movement_id])]


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)


@pytest.fixture
def junction(make_junction: Callable[..., Junction]) -> Junction:
    return make_junction(movements=[NORTH, EAST], phases=PHASES, timing=timing(90))


NORTH_ID, EAST_ID = PhaseId("n"), PhaseId("e")


def demand(north: tuple[float, float], east: tuple[float, float]) -> dict[PhaseId, PhaseDemand]:
    """Load and useful seconds of green for each phase."""
    return {
        NORTH_ID: PhaseDemand(north[0], seconds(north[1])),
        EAST_ID: PhaseDemand(east[0], seconds(east[1])),
    }


def greens(plan: SignalPlan) -> dict[str, float]:
    return {phase_id: round(green.total_seconds(), 3) for phase_id, green in plan.greens}


@pytest.mark.parametrize(
    ("north", "east", "expected"),
    [
        pytest.param((0.76, 99), (0.19, 99), {"n": 58, "e": 22}, id="documented example"),
        pytest.param((0.5, 99), (0.5, 99), {"n": 40, "e": 40}, id="equal demand"),
        pytest.param((1.0, 99), (0.0, 0), {"n": 60, "e": 10}, id="never above the maximum"),
        pytest.param((0.9, 99), (0.1, 4), {"n": 60, "e": 10}, id="nobody goes below the minimum"),
        pytest.param((0.9, 15), (0.1, 45), {"n": 15, "e": 45}, id="unused time is passed on"),
        pytest.param((0.9, 15), (0.1, 12), {"n": 15, "e": 12}, id="less demand, shorter cycle"),
        pytest.param((0.0, 0), (0.0, 0), {"n": 10, "e": 10}, id="empty junction"),
        pytest.param((0.0, 50), (0.0, 50), {"n": 10, "e": 10}, id="no load, no extra time"),
        pytest.param((9.0, 9999), (9.0, 9999), {"n": 40, "e": 40}, id="far above capacity"),
    ],
)
def test_green_is_shared_by_demand(
    junction: Junction,
    north: tuple[float, float],
    east: tuple[float, float],
    expected: dict[str, float],
) -> None:
    assert greens(demand_plan(junction, demand(north, east))) == expected


def test_phase_without_demand_can_be_left_out(junction: Junction) -> None:
    plan = demand_plan(junction, {EAST_ID: PhaseDemand(0.5, seconds(30))})

    assert greens(plan) == {"e": 30}


def three_phases(cycle: float) -> Junction:
    movements = [
        Movement(MovementId(direction), direction, Turn.STRAIGHT_OR_RIGHT, 20, 12)
        for direction in (Direction.NORTH, Direction.EAST, Direction.SOUTH)
    ]
    phases = [Phase(PhaseId(item.movement_id), [item.movement_id]) for item in movements]
    return Junction(JunctionId("j"), "Main", movements, phases, timing(cycle))


needs = st.tuples(st.floats(0, 1), st.floats(0, 200))


@given(needs=st.lists(needs, min_size=3, max_size=3), cycle=st.floats(90, 190))
def test_every_demand_gives_a_safe_plan(needs: list[tuple[float, float]], cycle: float) -> None:
    junction = three_phases(cycle)
    asked = {
        phase.phase_id: PhaseDemand(load, seconds(useful))
        for phase, (load, useful) in zip(junction.phases, needs, strict=True)
    }

    plan = demand_plan(junction, asked)

    # SignalPlan itself checks the limits, so building it is most of the test.
    assert [phase_id for phase_id, _ in plan.greens] == list(asked)
    for phase_id, green in plan.greens:
        assert green <= max(asked[phase_id].useful_green, junction.timing.min_green)


@pytest.mark.parametrize(
    ("times", "message"),
    [
        ({NORTH_ID: 60.001, EAST_ID: 10}, "every green"),
        ({NORTH_ID: 40, EAST_ID: 9.999}, "every green"),
        ({NORTH_ID: 40, EAST_ID: 40.001}, "longer than a cycle"),
        ({}, "phases of its junction"),
        ({PhaseId("ghost"): 20}, "phases of its junction"),
    ],
)
def test_unsafe_plan_is_rejected(
    junction: Junction, times: dict[PhaseId, float], message: str
) -> None:
    with pytest.raises(InvalidValueError, match=message):
        SignalPlan(junction, {phase_id: seconds(time) for phase_id, time in times.items()})


@pytest.mark.parametrize(("load", "useful"), [(-0.1, 10), (0.5, -1), (math.nan, 10)])
def test_impossible_demand_is_rejected(load: float, useful: float) -> None:
    with pytest.raises(InvalidValueError):
        PhaseDemand(load, seconds(useful))


@given(cycle=st.floats(90, 190))
def test_fixed_plan_fills_the_cycle_with_equal_greens(cycle: float) -> None:
    junction = three_phases(cycle)
    times = [green for _, green in fixed_plan(junction).greens]

    assert max(times) - min(times) <= timedelta(microseconds=1)
    assert sum(times, timedelta(0)) == junction.green_per_cycle
