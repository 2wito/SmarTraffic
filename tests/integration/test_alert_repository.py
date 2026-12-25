from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.databases import INTEGRITY_ERRORS

from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.infrastructure.sql.alert_repository import SqlAlertRepository
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.junction_repository import SqlJunctionRepository

J1, J2 = JunctionId("j1"), JunctionId("j2")
NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
ALERT = Alert(J1, MovementId("north_left"), AlertKind.POSSIBLE_INCIDENT, NOON, NOON + 5 * MINUTE)


@pytest.fixture
def repository(database: Database, make_junction: Callable[..., Junction]) -> SqlAlertRepository:
    junctions = SqlJunctionRepository(database)
    junctions.add(make_junction(junction_id=J1))
    junctions.add(make_junction(junction_id=J2))
    return SqlAlertRepository(database)


def test_active_alerts_are_listed_per_junction_longest_running_first(
    repository: SqlAlertRepository,
) -> None:
    older = replace(ALERT, movement_id=MovementId("east_left"), started_at=NOON - MINUTE)
    elsewhere = replace(ALERT, junction_id=J2)
    for alert in (ALERT, older, elsewhere):
        repository.open(alert)

    assert repository.list_active(J1) == [older, ALERT]
    assert repository.list_active(J2) == [elsewhere]


def test_movement_has_at_most_one_active_alert(repository: SqlAlertRepository) -> None:
    repository.open(ALERT)
    repository.open(replace(ALERT, kind=AlertKind.LONG_WAIT))

    assert repository.list_active(J1) == [ALERT]


def test_resolved_alert_is_kept_as_history(
    repository: SqlAlertRepository, database: Database
) -> None:
    repository.open(ALERT)
    repository.resolve(ALERT, NOON + 9 * MINUTE)
    repository.resolve(ALERT, NOON + 10 * MINUTE)
    again = replace(ALERT, started_at=NOON + 20 * MINUTE, detected_at=NOON + 25 * MINUTE)
    repository.open(again)

    assert repository.list_active(J1) == [again]
    assert repository.count() == 2
    stored = database.execute("SELECT resolved_at_us - started_at_us AS us FROM alerts")
    assert [row["us"] for row in stored] == [9 * 60 * 1_000_000, None]


def test_alert_of_an_unknown_movement_is_refused(repository: SqlAlertRepository) -> None:
    with pytest.raises(INTEGRITY_ERRORS):
        repository.open(replace(ALERT, movement_id=MovementId("ghost")))
