import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.infrastructure.sqlite.alert_repository import SqliteAlertRepository
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository

J1, J2 = JunctionId("j1"), JunctionId("j2")
NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
ALERT = Alert(J1, MovementId("north_left"), AlertKind.POSSIBLE_INCIDENT, NOON, NOON + 5 * MINUTE)


@pytest.fixture
def repository(
    connection: sqlite3.Connection, make_junction: Callable[..., Junction]
) -> SqliteAlertRepository:
    junctions = SqliteJunctionRepository(connection)
    junctions.add(make_junction(junction_id=J1))
    junctions.add(make_junction(junction_id=J2))
    return SqliteAlertRepository(connection)


def test_active_alerts_are_listed_per_junction_longest_running_first(
    repository: SqliteAlertRepository,
) -> None:
    older = replace(ALERT, movement_id=MovementId("east_left"), started_at=NOON - MINUTE)
    elsewhere = replace(ALERT, junction_id=J2)
    for alert in (ALERT, older, elsewhere):
        repository.open(alert)

    assert repository.list_active(J1) == [older, ALERT]
    assert repository.list_active(J2) == [elsewhere]


def test_movement_has_at_most_one_active_alert(repository: SqliteAlertRepository) -> None:
    repository.open(ALERT)
    repository.open(replace(ALERT, kind=AlertKind.LONG_WAIT))

    assert repository.list_active(J1) == [ALERT]


def test_resolved_alert_is_kept_as_history(
    repository: SqliteAlertRepository, connection: sqlite3.Connection
) -> None:
    repository.open(ALERT)
    repository.resolve(ALERT, NOON + 9 * MINUTE)
    repository.resolve(ALERT, NOON + 10 * MINUTE)
    again = replace(ALERT, started_at=NOON + 20 * MINUTE, detected_at=NOON + 25 * MINUTE)
    repository.open(again)

    assert repository.list_active(J1) == [again]
    assert repository.count() == 2
    stored = connection.execute("SELECT resolved_at_us - started_at_us FROM alerts").fetchall()
    assert [row[0] for row in stored] == [9 * 60 * 1_000_000, None]


def test_alert_of_an_unknown_movement_is_refused(repository: SqliteAlertRepository) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repository.open(replace(ALERT, movement_id=MovementId("ghost")))
