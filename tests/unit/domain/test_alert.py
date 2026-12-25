from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.builders import timing

from smart_traffic.domain.alert import Alert, AlertKind, AlertRule
from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.vehicle_queue import VehicleQueue

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
LIMIT = timedelta(seconds=300)
LOCATION = (JunctionId("j1"), MovementId("north_left"))


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def queue(*arrivals: float, moved: float | None = None) -> VehicleQueue:
    return VehicleQueue(tuple(map(at, arrivals)), None if moved is None else at(moved))


def alert(kind: AlertKind, started: float, detected: float) -> Alert:
    return Alert(*LOCATION, kind, at(started), at(detected))


INCIDENT = alert(AlertKind.POSSIBLE_INCIDENT, 0, 300)
LONG_WAIT = alert(AlertKind.LONG_WAIT, 0, 300)
LATE_WAIT = alert(AlertKind.LONG_WAIT, 10, 350)


@pytest.mark.parametrize(
    ("state", "active", "now", "expected"),
    [
        pytest.param(queue(), None, 999, None, id="empty road"),
        pytest.param(queue(0), None, 299, None, id="just below the limit"),
        pytest.param(queue(0), None, 300, INCIDENT, id="nobody leaves: possible incident"),
        pytest.param(queue(0, moved=200), None, 300, LONG_WAIT, id="traffic moves: long wait"),
        pytest.param(queue(0), INCIDENT, 900, INCIDENT, id="incident continues unchanged"),
        pytest.param(queue(), INCIDENT, 9000, INCIDENT, id="forgotten vehicles keep it open"),
        pytest.param(queue(290, moved=310), INCIDENT, 311, None, id="traffic moves again"),
        pytest.param(
            queue(290, moved=310),
            INCIDENT,
            610,
            alert(AlertKind.POSSIBLE_INCIDENT, 310, 610),
            id="moved once and got stuck again",
        ),
        pytest.param(queue(60, moved=310), INCIDENT, 350, None, id="incident over, short of limit"),
        pytest.param(queue(10, moved=310), INCIDENT, 350, LATE_WAIT, id="incident leaves a jam"),
        pytest.param(queue(100, moved=339), LONG_WAIT, 340, LONG_WAIT, id="wait at 80 percent"),
        pytest.param(queue(101, moved=339), LONG_WAIT, 340, None, id="wait below 80 percent"),
        pytest.param(queue(100, moved=339), None, 340, None, id="80 percent opens nothing new"),
        pytest.param(
            queue(0, moved=200),
            LONG_WAIT,
            500,
            alert(AlertKind.POSSIBLE_INCIDENT, 200, 500),
            id="long wait becomes an incident",
        ),
        pytest.param(queue(400), None, 0, None, id="clock set back"),
    ],
)
def test_alert_that_should_be_active(
    state: VehicleQueue, active: Alert | None, now: float, expected: Alert | None
) -> None:
    assert AlertRule().evaluate(LOCATION, state, active, LIMIT, at(now)) == expected


@pytest.mark.parametrize(("cycle", "expected"), [(120, 300), (150, 300), (200.5, 401)])
def test_limit_always_covers_two_cycles(cycle: float, expected: int) -> None:
    assert AlertRule().limit(timing(cycle)) == timedelta(seconds=expected)


@pytest.mark.parametrize(
    "build",
    [
        lambda: AlertRule(shortest_limit=timedelta(seconds=-1)),
        lambda: AlertRule(cycles=1),
        lambda: replace(INCIDENT, detected_at=at(-1)),
        lambda: replace(INCIDENT, started_at=datetime(2026, 1, 1)),  # noqa: DTZ001
        lambda: replace(INCIDENT, kind="fire"),  # type: ignore[arg-type]
    ],
)
def test_impossible_values_are_rejected(build: Callable[[], object]) -> None:
    with pytest.raises(InvalidValueError):
        build()
