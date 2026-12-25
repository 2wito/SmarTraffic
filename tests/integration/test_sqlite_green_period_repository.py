import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from smart_traffic.domain.identifiers import JunctionId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import GreenPeriod, SignalMode
from smart_traffic.infrastructure.sqlite.green_period_repository import (
    SqliteGreenPeriodRepository,
)
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository

J1, J2 = JunctionId("j1"), JunctionId("j2")
NOON = datetime(2026, 1, 1, 12, 0, 0, 1, tzinfo=UTC)
GREEN = GreenPeriod(
    J1, PhaseId("east_west_left"), NOON, NOON + timedelta(seconds=10.5), SignalMode.ADAPTIVE
)


@pytest.fixture
def repository(
    connection: sqlite3.Connection, make_junction: Callable[..., Junction]
) -> SqliteGreenPeriodRepository:
    junctions = SqliteJunctionRepository(connection)
    junctions.add(make_junction(junction_id=J1))
    junctions.add(make_junction(junction_id=J2))
    return SqliteGreenPeriodRepository(connection)


def test_green_is_read_back_exactly(repository: SqliteGreenPeriodRepository) -> None:
    repository.save(GREEN)

    assert repository.get_latest(J1) == GREEN
    assert repository.get_latest(J2) is None


def test_changed_end_replaces_the_stored_one(
    repository: SqliteGreenPeriodRepository, connection: sqlite3.Connection
) -> None:
    longer = replace(GREEN, ends_at=NOON + timedelta(minutes=1), mode=SignalMode.EMERGENCY)
    repository.save(GREEN)
    repository.save(longer)

    assert repository.get_latest(J1) == longer
    assert connection.execute("SELECT count(*) FROM green_periods").fetchone()[0] == 1


def test_light_stored_last_is_the_latest_even_if_the_clock_went_back(
    repository: SqliteGreenPeriodRepository,
) -> None:
    earlier = replace(GREEN, started_at=NOON - timedelta(hours=1))
    repository.save(GREEN)
    repository.save(earlier)

    assert repository.get_latest(J1) == earlier


def test_unknown_phase_is_refused(repository: SqliteGreenPeriodRepository) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repository.save(replace(GREEN, phase_id=PhaseId("ghost")))


def test_lights_that_overlap_a_period_are_listed_in_order(
    repository: SqliteGreenPeriodRepository,
) -> None:
    def green(start: float, end: float, junction_id: JunctionId = J1) -> GreenPeriod:
        times = (NOON + timedelta(seconds=start), NOON + timedelta(seconds=end))
        return GreenPeriod(junction_id, PhaseId("east_west_left"), *times, SignalMode.FIXED)

    before, first, last, after = green(-20, 0), green(-5, 5), green(50, 70), green(60, 80)
    for period in (after, last, first, before, green(1, 9, J2)):
        repository.save(period)

    assert repository.list_between(J1, NOON, NOON + timedelta(minutes=1)) == [first, last]
