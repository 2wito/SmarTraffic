import math
from dataclasses import FrozenInstanceError
from itertools import product
from typing import Any

import pytest

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import MovementId
from smart_traffic.domain.movement import (
    MAX_FLOW_PER_MINUTE,
    MAX_QUEUE_CAPACITY,
    Direction,
    Movement,
    Turn,
)


def make_movement(
    direction: Direction,
    turn: Turn = Turn.STRAIGHT_OR_RIGHT,
    queue_capacity: int = 20,
    max_flow_per_minute: float = 30.0,
) -> Movement:
    movement_id = MovementId(f"{direction}_{turn}")
    return Movement(movement_id, direction, turn, queue_capacity, max_flow_per_minute)


STRAIGHT, LEFT = Turn.STRAIGHT_OR_RIGHT, Turn.LEFT


@pytest.mark.parametrize(
    ("other_direction", "north_turn", "other_turn", "expected"),
    [
        (Direction.NORTH, STRAIGHT, LEFT, False),
        (Direction.SOUTH, STRAIGHT, STRAIGHT, False),
        (Direction.SOUTH, LEFT, LEFT, False),
        (Direction.SOUTH, LEFT, STRAIGHT, True),
        (Direction.SOUTH, STRAIGHT, LEFT, True),
        (Direction.EAST, STRAIGHT, STRAIGHT, True),
        (Direction.EAST, LEFT, LEFT, True),
        (Direction.WEST, LEFT, STRAIGHT, True),
        (Direction.WEST, STRAIGHT, LEFT, True),
    ],
)
def test_conflicts_with_traffic_from_the_north(
    other_direction: Direction, north_turn: Turn, other_turn: Turn, expected: bool
) -> None:
    north = make_movement(Direction.NORTH, north_turn)
    other = make_movement(other_direction, other_turn)

    assert north.conflicts_with(other) is expected


def test_conflict_is_symmetric_and_a_movement_never_conflicts_with_itself() -> None:
    movements = [make_movement(direction, turn) for direction in Direction for turn in Turn]

    for first, second in product(movements, repeat=2):
        assert first.conflicts_with(second) == second.conflicts_with(first)
    assert not any(movement.conflicts_with(movement) for movement in movements)


@pytest.mark.parametrize("capacity", [0, -1])
def test_capacity_below_one_is_rejected(capacity: int) -> None:
    with pytest.raises(InvalidValueError, match="queue_capacity"):
        make_movement(Direction.NORTH, queue_capacity=capacity)


@pytest.mark.parametrize("flow", [0.0, -5.0, math.nan, math.inf])
def test_impossible_flow_is_rejected(flow: float) -> None:
    with pytest.raises(InvalidValueError, match="max_flow_per_minute"):
        make_movement(Direction.NORTH, max_flow_per_minute=flow)


def test_blank_id_is_rejected() -> None:
    with pytest.raises(InvalidValueError, match="movement_id"):
        Movement(MovementId(""), Direction.NORTH, Turn.LEFT, 20, 30.0)


def test_smallest_valid_movement_is_accepted_and_immutable() -> None:
    movement = make_movement(Direction.NORTH, queue_capacity=1, max_flow_per_minute=0.1)

    with pytest.raises(FrozenInstanceError):
        movement.queue_capacity = 5  # type: ignore[misc]


@pytest.mark.parametrize("field", ["direction", "turn"])
def test_unknown_direction_or_turn_is_rejected(field: str) -> None:
    values: dict[str, Any] = {"direction": Direction.NORTH, "turn": Turn.LEFT, field: "up"}

    with pytest.raises(InvalidValueError, match=field):
        Movement(MovementId("m"), queue_capacity=20, max_flow_per_minute=30.0, **values)


def test_unrealistic_limits_are_rejected() -> None:
    with pytest.raises(InvalidValueError, match="queue_capacity"):
        make_movement(Direction.NORTH, queue_capacity=MAX_QUEUE_CAPACITY + 1)
    with pytest.raises(InvalidValueError, match="max_flow_per_minute"):
        make_movement(Direction.NORTH, max_flow_per_minute=MAX_FLOW_PER_MINUTE + 1)
