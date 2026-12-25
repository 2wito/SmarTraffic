from collections.abc import Callable
from datetime import timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.builders import timing

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.signal import Phase
from smart_traffic.domain.signal_plan import SignalPlan

NORTH = Movement(MovementId("n"), Direction.NORTH, Turn.STRAIGHT_OR_RIGHT, 20, 12)
EAST = Movement(MovementId("e"), Direction.EAST, Turn.STRAIGHT_OR_RIGHT, 20, 12)
PHASES = [Phase(PhaseId("n"), [NORTH.movement_id]), Phase(PhaseId("e"), [EAST.movement_id])]


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)


@pytest.fixture
def junction(make_junction: Callable[..., Junction]) -> Junction:
    return make_junction(movements=[NORTH, EAST], phases=PHASES, timing=timing(90))


def plan(junction: Junction, north: float, east: float) -> SignalPlan:
    return SignalPlan(junction, {PhaseId("n"): seconds(north), PhaseId("e"): seconds(east)})


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (0, {"n"}),
        (57.999, {"n"}),
        (58, set()),
        (62.999, set()),
        (63, {"e"}),
        (84.999, {"e"}),
        (85, set()),
        (89.999, set()),
        (90, {"n"}),
        (90 * 1000 + 63, {"e"}),
    ],
)
def test_lights_follow_the_plan(junction: Junction, elapsed: float, expected: set[str]) -> None:
    assert plan(junction, 58, 22).green_movements(seconds(elapsed)) == expected


@pytest.mark.parametrize(
    ("north", "east", "message"),
    [
        (70.5, 9.5, "every green"),
        (61, 19, "every green"),
        (40, 39.999, "add up"),
        (40, 41, "add up"),
        (-10, 90, "every green"),
    ],
)
def test_unsafe_plan_is_rejected(
    junction: Junction, north: float, east: float, message: str
) -> None:
    with pytest.raises(InvalidValueError, match=message):
        plan(junction, north, east)


def test_plan_must_cover_exactly_the_phases(junction: Junction) -> None:
    with pytest.raises(InvalidValueError, match="every phase"):
        SignalPlan(junction, {PhaseId("n"): seconds(80)})


@given(cycle=st.floats(90, 190))
def test_equal_greens_are_valid_and_differ_by_a_microsecond_at_most(cycle: float) -> None:
    turns = [
        Movement(MovementId(f"{direction}"), direction, Turn.STRAIGHT_OR_RIGHT, 20, 12)
        for direction in (Direction.NORTH, Direction.EAST, Direction.SOUTH)
    ]
    phases = [Phase(PhaseId(turn.movement_id), [turn.movement_id]) for turn in turns]
    three_phases = Junction("j", "Main", turns, phases, timing(cycle))  # type: ignore[arg-type]

    greens = SignalPlan.with_equal_greens(three_phases).greens

    assert max(greens) - min(greens) <= timedelta(microseconds=1)
