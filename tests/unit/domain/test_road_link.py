from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.road_link import RoadLink

NORTH = MovementId("north")
ROAD = RoadLink(JunctionId("a"), NORTH, JunctionId("b"), NORTH, timedelta(seconds=30), 0.8)


@pytest.mark.parametrize(
    "change",
    [
        {"to_junction": "a"},
        {"to_movement": ""},
        {"travel_time": timedelta(0)},
        {"travel_time": timedelta(seconds=-5)},
        {"travel_time": timedelta(hours=1)},
        {"share": 0},
        {"share": -0.1},
        {"share": 1.01},
        {"share": float("nan")},
    ],
)
def test_impossible_road_is_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(InvalidValueError):
        replace(ROAD, **change)
