"""A stream of traffic through a junction, such as "from the north, turning left"."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from smart_traffic.domain.identifiers import MovementId
from smart_traffic.domain.validation import (
    require_member,
    require_positive,
    require_text,
    require_whole_number,
)

# Far beyond any real junction. They catch wrong units and corrupted numbers.
MAX_QUEUE_CAPACITY: Final = 1_000
MAX_FLOW_PER_MINUTE: Final = 1_000.0


class Direction(StrEnum):
    """The side of the junction from which traffic arrives."""

    NORTH = "north"
    EAST = "east"
    SOUTH = "south"
    WEST = "west"

    def is_perpendicular_to(self, other: "Direction") -> bool:
        """Return whether the two directions belong to crossing roads."""
        north_south = {Direction.NORTH, Direction.SOUTH}
        return (self in north_south) != (other in north_south)


class Turn(StrEnum):
    """Where the traffic is heading. Right turns share the lanes going straight."""

    STRAIGHT_OR_RIGHT = "straight_or_right"
    LEFT = "left"


@dataclass(frozen=True, slots=True)
class Movement:
    """Traffic that queues in its own lanes and is detected by its own sensors.

    Left turns are separate movements, so they have their own queue and score
    and are never released against oncoming traffic.

    Attributes:
        movement_id: Identifier, unique within the junction.
        direction: Side from which the traffic arrives.
        turn: Where the traffic is heading.
        queue_capacity: Number of vehicles that fit in the lanes.
        max_flow_per_minute: Highest arrival rate the lanes are designed for.
    """

    movement_id: MovementId
    direction: Direction
    turn: Turn
    queue_capacity: int
    max_flow_per_minute: float

    def __post_init__(self) -> None:
        require_text("movement_id", self.movement_id)
        require_member("direction", self.direction, Direction)
        require_member("turn", self.turn, Turn)
        require_whole_number("queue_capacity", self.queue_capacity, 1, MAX_QUEUE_CAPACITY)
        require_positive("max_flow_per_minute", self.max_flow_per_minute, MAX_FLOW_PER_MINUTE)

    def conflicts_with(self, other: "Movement") -> bool:
        """Return whether both movements need the same space at the same time.

        Crossing roads always conflict. Oncoming traffic conflicts when exactly one
        side turns left; two opposite left turns pass each other safely.
        """
        if self.direction == other.direction:
            return False
        return self.direction.is_perpendicular_to(other.direction) or self.turn != other.turn
