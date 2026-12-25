from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.databases import INTEGRITY_ERRORS, count_rows

from smart_traffic.domain.congestion import (
    JunctionCongestion,
    MovementCongestion,
    TrafficMeasurement,
)
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.infrastructure.sql.congestion_repository import SqlCongestionRepository
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.junction_repository import SqlJunctionRepository

J1, J2 = JunctionId("j1"), JunctionId("j2")
NOON = datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
RESULT = JunctionCongestion(
    junction_id=J1,
    measured_at=NOON,
    load=0.1 + 0.2,
    movements=(
        MovementCongestion(
            MovementId("west_left"),
            TrafficMeasurement(3, timedelta(seconds=1, microseconds=7), 1 / 3),
            0.4,
        ),
        MovementCongestion(MovementId("east_left"), TrafficMeasurement(0, timedelta(0), 0.0), 0.0),
    ),
)


@pytest.fixture
def repository(
    database: Database, make_junction: Callable[..., Junction]
) -> SqlCongestionRepository:
    junctions = SqlJunctionRepository(database)
    junctions.add(make_junction(junction_id=J1))
    junctions.add(make_junction(junction_id=J2))
    return SqlCongestionRepository(database)


def test_junction_without_results_has_no_latest(repository: SqlCongestionRepository) -> None:
    repository.add(RESULT)

    assert repository.get_latest(J2) is None


def test_result_is_read_back_exactly(repository: SqlCongestionRepository) -> None:
    repository.add(RESULT)

    assert repository.get_latest(J1) == RESULT


def test_latest_is_chosen_by_time_and_not_by_insertion(
    repository: SqlCongestionRepository,
) -> None:
    newest = replace(RESULT, measured_at=NOON + MINUTE)
    repository.add(newest)
    repository.add(RESULT)

    assert repository.get_latest(J1) == newest


def test_last_stored_wins_when_times_are_equal(repository: SqlCongestionRepository) -> None:
    repository.add(RESULT)
    repository.add(replace(RESULT, load=0.9))

    latest = repository.get_latest(J1)

    assert latest is not None
    assert latest.load == 0.9


def test_result_of_an_unknown_junction_leaves_no_trace(
    repository: SqlCongestionRepository, database: Database
) -> None:
    with pytest.raises(INTEGRITY_ERRORS):
        repository.add(replace(RESULT, junction_id=JunctionId("ghost")))

    assert count_rows(database, "movement_snapshots") == 0
