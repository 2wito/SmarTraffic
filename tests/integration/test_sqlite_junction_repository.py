import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from tests.builders import timing

from smart_traffic.application.errors import JunctionAlreadyExistsError, UnknownJunctionError
from smart_traffic.domain.errors import DomainError
from smart_traffic.domain.identifiers import JunctionId
from smart_traffic.domain.junction import Junction
from smart_traffic.infrastructure.sqlite.connection import open_connection
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository

type JunctionFactory = Callable[..., Junction]


@pytest.fixture
def repository(connection: sqlite3.Connection) -> SqliteJunctionRepository:
    return SqliteJunctionRepository(connection)


def test_junction_survives_reopening_the_database(
    repository: SqliteJunctionRepository, database_path: Path, make_junction: JunctionFactory
) -> None:
    junction = make_junction()
    repository.add(junction)

    with closing(open_connection(database_path)) as other:
        assert SqliteJunctionRepository(other).get(junction.junction_id) == junction


def test_order_of_movements_and_phases_is_kept(
    repository: SqliteJunctionRepository, make_junction: JunctionFactory
) -> None:
    original = make_junction()
    reversed_junction = make_junction(
        movements=reversed(original.movements), phases=reversed(original.phases)
    )
    repository.add(reversed_junction)

    assert repository.get(original.junction_id) == reversed_junction


def test_text_is_stored_literally(
    repository: SqliteJunctionRepository, make_junction: JunctionFactory
) -> None:
    name = "צומת 'הרצל'; DROP TABLE junctions; --"
    repository.add(make_junction(name=name))

    assert repository.get(JunctionId("j1")).name == name


def test_unknown_junction_is_reported(repository: SqliteJunctionRepository) -> None:
    with pytest.raises(UnknownJunctionError, match="ghost"):
        repository.get(JunctionId("ghost"))


def test_existing_junction_is_not_overwritten(
    repository: SqliteJunctionRepository, make_junction: JunctionFactory
) -> None:
    repository.add(make_junction(name="First"))

    with pytest.raises(JunctionAlreadyExistsError, match="j1"):
        repository.add(make_junction(name="Second"))

    assert [junction.name for junction in repository.list_all()] == ["First"]


def test_junctions_are_listed_in_the_order_they_were_added(
    repository: SqliteJunctionRepository, make_junction: JunctionFactory
) -> None:
    second = make_junction(junction_id=JunctionId("j2"))
    first = make_junction(junction_id=JunctionId("j1"))
    repository.add(second)
    repository.add(first)

    assert repository.list_all() == [second, first]


def test_empty_database_lists_nothing(repository: SqliteJunctionRepository) -> None:
    assert repository.list_all() == []


@pytest.mark.parametrize(
    "corruption",
    [
        "UPDATE movements SET queue_capacity = -5",
        "UPDATE movements SET direction = 'up'",
        "UPDATE junctions SET cycle_us = -90",
        "DELETE FROM phase_movements WHERE movement_id = 'north_left'",
    ],
)
def test_junction_corrupted_in_the_database_is_not_loaded(
    repository: SqliteJunctionRepository,
    connection: sqlite3.Connection,
    make_junction: JunctionFactory,
    corruption: str,
) -> None:
    repository.add(make_junction())
    connection.execute(corruption)

    with pytest.raises((DomainError, ValueError)):
        repository.get(JunctionId("j1"))


def test_fractions_of_a_second_are_stored_exactly(
    repository: SqliteJunctionRepository, make_junction: JunctionFactory
) -> None:
    junction = make_junction(timing=timing(57.6, 10.1, 60, 3.1, 1.2))
    repository.add(junction)

    assert repository.get(junction.junction_id).timing == junction.timing
