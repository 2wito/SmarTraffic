from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta

import pytest
from tests.databases import INTEGRITY_ERRORS

from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.junction_repository import SqlJunctionRepository
from smart_traffic.infrastructure.sql.road_link_repository import SqlRoadLinkRepository

NORTH, SOUTH = MovementId("north_left"), MovementId("south_left")
ROAD = RoadLink(
    JunctionId("j1"), NORTH, JunctionId("j2"), NORTH, timedelta(seconds=30.000001), 1 / 3
)


@pytest.fixture
def repository(database: Database, make_junction: Callable[..., Junction]) -> SqlRoadLinkRepository:
    junctions = SqlJunctionRepository(database)
    for junction_id in ("j1", "j2"):
        junctions.add(make_junction(junction_id=JunctionId(junction_id)))
    return SqlRoadLinkRepository(database)


def test_roads_are_read_back_exactly_and_in_order(repository: SqlRoadLinkRepository) -> None:
    back = replace(
        ROAD, from_junction=JunctionId("j2"), to_junction=JunctionId("j1"), from_movement=SOUTH
    )
    repository.add(back)
    repository.add(ROAD)

    assert repository.list_all() == [back, ROAD]


def test_same_road_cannot_be_added_twice(repository: SqlRoadLinkRepository) -> None:
    repository.add(ROAD)

    with pytest.raises(INTEGRITY_ERRORS):
        repository.add(replace(ROAD, share=0.5))


def test_road_to_an_unknown_junction_is_refused(repository: SqlRoadLinkRepository) -> None:
    with pytest.raises(INTEGRITY_ERRORS):
        repository.add(replace(ROAD, to_junction=JunctionId("ghost")))
