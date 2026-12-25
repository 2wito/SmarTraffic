"""A road that leads from one junction to the next."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.validation import require_duration, require_positive, require_text

SHORTEST_TRAVEL: Final = timedelta(seconds=1)
LONGEST_TRAVEL: Final = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class RoadLink:
    """Vehicles that leave one movement and arrive later at another junction.

    Attributes:
        from_junction: Junction that the vehicles leave.
        from_movement: Movement with which they leave it.
        to_junction: Junction at which they arrive.
        to_movement: Movement in which they arrive.
        travel_time: Usual time from one stop line to the other.
        share: Part of the vehicles that continue to the next junction.
    """

    from_junction: JunctionId
    from_movement: MovementId
    to_junction: JunctionId
    to_movement: MovementId
    travel_time: timedelta
    share: float

    def __post_init__(self) -> None:
        for name in ("from_junction", "from_movement", "to_junction", "to_movement"):
            require_text(name, getattr(self, name))
        if self.from_junction == self.to_junction:
            raise InvalidValueError("a road must lead to another junction")
        require_duration("travel_time", self.travel_time, SHORTEST_TRAVEL, LONGEST_TRAVEL)
        require_positive("share", self.share, 1)
