from collections.abc import Callable
from datetime import timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.builders import timing

from smart_traffic.domain.errors import (
    InvalidJunctionError,
    InvalidValueError,
    UnknownMovementError,
    UnknownPhaseError,
)
from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.signal import Phase

type JunctionFactory = Callable[..., Junction]

NORTH = Movement(MovementId("north"), Direction.NORTH, Turn.STRAIGHT_OR_RIGHT, 20, 30.0)
EAST = Movement(MovementId("east"), Direction.EAST, Turn.STRAIGHT_OR_RIGHT, 20, 30.0)
SOUTH_LEFT = Movement(MovementId("south_left"), Direction.SOUTH, Turn.LEFT, 8, 10.0)
NORTH_PHASE = Phase(PhaseId("n"), [NORTH.movement_id])
EAST_PHASE = Phase(PhaseId("e"), [EAST.movement_id])


def test_green_time_excludes_the_clearance_of_every_phase(make_junction: JunctionFactory) -> None:
    assert make_junction().green_per_cycle == timedelta(seconds=100)


def test_known_movement_is_returned(make_junction: JunctionFactory) -> None:
    movement = make_junction().get_movement(MovementId("west_left"))

    assert (movement.direction, movement.turn) == (Direction.WEST, Turn.LEFT)


def test_unknown_movement_is_reported_with_its_context(make_junction: JunctionFactory) -> None:
    with pytest.raises(UnknownMovementError) as caught:
        make_junction().get_movement(MovementId("ghost"))

    assert (caught.value.junction_id, caught.value.movement_id) == ("j1", "ghost")


def test_single_phase_junction_is_allowed(make_junction: JunctionFactory) -> None:
    junction = make_junction(
        movements=[NORTH], phases=[NORTH_PHASE], timing=timing(40, 10, 60, 4, 1)
    )

    assert junction.green_per_cycle == timedelta(seconds=35)


def test_movement_may_be_served_by_two_phases(make_junction: JunctionFactory) -> None:
    second_north_phase = Phase(PhaseId("n2"), [NORTH.movement_id])

    junction = make_junction(movements=[NORTH], phases=[NORTH_PHASE, second_north_phase])

    assert len(junction.phases) == 2


def test_junction_does_not_follow_later_changes_to_its_input(
    make_junction: JunctionFactory,
) -> None:
    movements = [NORTH, EAST]
    junction = make_junction(movements=movements, phases=[NORTH_PHASE, EAST_PHASE])

    movements.clear()

    assert junction.movements == (NORTH, EAST)


@pytest.mark.parametrize("field", ["junction_id", "name"])
def test_blank_text_is_rejected(make_junction: JunctionFactory, field: str) -> None:
    with pytest.raises(InvalidValueError, match=field):
        make_junction(**{field: " "})


@pytest.mark.parametrize(
    ("movements", "phases", "message"),
    [
        ([], [], "at least one movement"),
        ([NORTH, NORTH], [NORTH_PHASE], "duplicate movement ids"),
        ([NORTH], [NORTH_PHASE, NORTH_PHASE], "duplicate phase ids"),
        ([NORTH], [NORTH_PHASE, EAST_PHASE], "unknown movements: .*east"),
        ([NORTH, EAST], [NORTH_PHASE], "never get a green light: .*east"),
        ([NORTH], [], "never get a green light: .*north"),
        (
            [NORTH, EAST],
            [Phase(PhaseId("all"), [NORTH.movement_id, EAST.movement_id])],
            "conflicting movements",
        ),
        (
            [NORTH, SOUTH_LEFT],
            [Phase(PhaseId("ns"), [NORTH.movement_id, SOUTH_LEFT.movement_id])],
            "conflicting movements",
        ),
        ([NORTH, SOUTH_LEFT], [NORTH_PHASE], "never get a green light: .*south_left"),
    ],
)
def test_inconsistent_layout_is_rejected(
    make_junction: JunctionFactory,
    movements: list[Movement],
    phases: list[Phase],
    message: str,
) -> None:
    with pytest.raises(InvalidJunctionError, match=message):
        make_junction(movements=movements, phases=phases)


@pytest.mark.parametrize("cycle", [60, 260])
def test_cycle_at_either_limit_is_accepted(make_junction: JunctionFactory, cycle: int) -> None:
    make_junction(timing=timing(cycle, 10, 60, 4, 1))


@pytest.mark.parametrize("cycle", [59, 261])
def test_cycle_that_cannot_fit_the_phases_is_rejected(
    make_junction: JunctionFactory, cycle: int
) -> None:
    with pytest.raises(InvalidJunctionError, match="the cycle leaves"):
        make_junction(timing=timing(cycle, 10, 60, 4, 1))


@given(
    cycle=st.integers(1, 300),
    min_green=st.integers(1, 60),
    extra_green=st.integers(0, 60),
    yellow=st.integers(3, 6),
    all_red=st.integers(1, 4),
)
def test_every_accepted_junction_can_give_all_phases_their_minimum(
    cycle: int, min_green: int, extra_green: int, yellow: int, all_red: int
) -> None:
    limits = timing(cycle, min_green, min_green + extra_green, yellow, all_red)
    green = cycle - 2 * (yellow + all_red)
    feasible = 2 * min_green <= green <= 2 * (min_green + extra_green)

    try:
        junction = Junction(
            JunctionId("j1"), "Main", [NORTH, EAST], [NORTH_PHASE, EAST_PHASE], limits
        )
    except InvalidJunctionError:
        assert not feasible
    else:
        assert feasible
        assert junction.green_per_cycle == timedelta(seconds=green)


def test_fractions_of_a_second_add_up_exactly(make_junction: JunctionFactory) -> None:
    """In floating point, 4 * (3.1 + 1.2) + 4 * 10.1 is not exactly 57.6."""
    junction = make_junction(timing=timing(57.6, 10.1, 60, 3.1, 1.2))

    assert junction.green_per_cycle == timedelta(seconds=40.4)


def test_phase_is_found_by_its_id(make_junction: JunctionFactory) -> None:
    junction = make_junction()

    assert junction.get_phase(PhaseId("east_west_left")).movement_ids == {"east_left", "west_left"}
    with pytest.raises(UnknownPhaseError, match="ghost"):
        junction.get_phase(PhaseId("ghost"))
