import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.infrastructure.sqlite.connection import open_connection
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository
from smart_traffic.infrastructure.sqlite.sensor_event_repository import (
    SqliteSensorEventRepository,
)

J1, J2 = JunctionId("j1"), JunctionId("j2")
START = datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=UTC)
SECOND = timedelta(seconds=1)
EVENT = SensorEvent(
    EventId("e1"), J1, MovementId("north_left"), SensorEventType.VEHICLE_ARRIVED, START
)


@pytest.fixture
def repository(
    connection: sqlite3.Connection, make_junction: Callable[..., Junction]
) -> SqliteSensorEventRepository:
    junctions = SqliteJunctionRepository(connection)
    junctions.add(make_junction(junction_id=J1))
    junctions.add(make_junction(junction_id=J2))
    return SqliteSensorEventRepository(connection)


def at(event_id: str, occurred_at: datetime) -> SensorEvent:
    return replace(EVENT, event_id=EventId(event_id), occurred_at=occurred_at)


@pytest.mark.parametrize("event_type", SensorEventType)
def test_event_is_read_back_exactly(
    repository: SqliteSensorEventRepository, event_type: SensorEventType
) -> None:
    event = replace(EVENT, event_type=event_type)

    assert repository.add(event) is True
    assert repository.list_between(J1, START, START + SECOND) == [event]


def test_first_version_of_a_repeated_event_wins(repository: SqliteSensorEventRepository) -> None:
    repository.add(EVENT)

    assert repository.add(replace(EVENT, movement_id=MovementId("east_left"))) is False
    assert repository.list_between(J1, START, START + SECOND) == [EVENT]


def test_junctions_may_use_the_same_event_id(repository: SqliteSensorEventRepository) -> None:
    other = replace(EVENT, junction_id=J2)

    assert repository.add(EVENT)
    assert repository.add(other)
    assert repository.list_between(J2, START, START + SECOND) == [other]


def test_events_received_out_of_order_are_listed_by_time(
    repository: SqliteSensorEventRepository,
) -> None:
    late, early = at("late", START + SECOND), at("early", START)
    same_time = at("a_same_time_as_late", START + SECOND)
    for event in (late, early, same_time):
        repository.add(event)

    assert repository.list_between(J1, START, START + 2 * SECOND) == [early, late, same_time]


def test_range_includes_its_start_and_excludes_its_end(
    repository: SqliteSensorEventRepository,
) -> None:
    first, last = at("first", START), at("last", START + SECOND)
    repository.add(first)
    repository.add(last)

    assert repository.list_between(J1, START, START + SECOND) == [first]
    assert repository.list_between(J1, START, START) == []


def test_events_can_be_limited_to_one_type(repository: SqliteSensorEventRepository) -> None:
    left = replace(at("left", START), event_type=SensorEventType.VEHICLE_DEPARTED)
    repository.add(EVENT)
    repository.add(left)

    only = SensorEventType.VEHICLE_DEPARTED
    assert repository.list_between(J1, START, START + SECOND, only=only) == [left]


def test_database_refuses_an_event_of_an_unknown_movement(
    repository: SqliteSensorEventRepository,
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repository.add(replace(EVENT, movement_id=MovementId("ghost")))


@pytest.mark.usefixtures("repository")
def test_event_delivered_by_many_writers_at_once_is_stored_once(database_path: Path) -> None:
    def deliver(_: int) -> int:
        with closing(open_connection(database_path)) as connection:
            repository = SqliteSensorEventRepository(connection)
            return sum(repository.add(at(f"e{number}", START)) for number in range(25))

    with ThreadPoolExecutor(max_workers=8) as pool:
        accepted = sum(pool.map(deliver, range(8)))

    assert accepted == 25
