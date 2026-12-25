import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from tests.builders import timing
from tests.fakes import FakeClock

from smart_traffic.application.alerting import AlertMonitor
from smart_traffic.application.analysis import AnalysisPolicy, AnalysisService
from smart_traffic.application.ingestion import IngestionPolicy, IngestionService
from smart_traffic.domain.alert import AlertRule
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.domain.identifiers import EventId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.domain.signal import LONGEST_CYCLE
from smart_traffic.infrastructure.sqlite.alert_repository import SqliteAlertRepository
from smart_traffic.infrastructure.sqlite.congestion_repository import SqliteCongestionRepository
from smart_traffic.infrastructure.sqlite.green_period_repository import (
    SqliteGreenPeriodRepository,
)
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository
from smart_traffic.infrastructure.sqlite.sensor_event_repository import (
    SqliteSensorEventRepository,
)

START = datetime(2026, 1, 1, 12, tzinfo=UTC)


def test_left_turn_that_fills_up_gets_the_highest_priority(
    connection: sqlite3.Connection, make_junction: Callable[..., Junction]
) -> None:
    junction = make_junction()
    junctions = SqliteJunctionRepository(connection)
    junctions.add(junction)
    events = SqliteSensorEventRepository(connection)
    congestion = SqliteCongestionRepository(connection)
    clock = FakeClock(START)
    ingestion = IngestionService(junctions, events, clock, IngestionPolicy())
    analysis = AnalysisService(
        junctions,
        events,
        congestion,
        SqliteGreenPeriodRepository(connection),
        alert_monitor=AlertMonitor(SqliteAlertRepository(connection), AlertRule()),
        clock=clock,
        model=CongestionModel(),
        policy=AnalysisPolicy(),
    )
    before = analysis.analyze(junction.junction_id)

    for number in range(20):
        clock.current = START + timedelta(seconds=number)
        ingestion.ingest(
            SensorEvent(
                EventId(f"e{number}"),
                junction.junction_id,
                MovementId("north_left"),
                SensorEventType.VEHICLE_ARRIVED,
                clock.now(),
            )
        )
    clock.current = START + timedelta(seconds=120)
    after = analysis.analyze(junction.junction_id)

    busiest = after.by_priority[0]
    assert before.score.value == 1
    assert busiest.movement_id == "north_left"
    assert busiest.measurement.queue_length == 20
    assert after.score > before.score
    assert congestion.get_latest(junction.junction_id) == after


def test_default_forgetting_time_leaves_room_for_the_longest_alert_limit() -> None:
    longest_cycle = timing(LONGEST_CYCLE.total_seconds())

    assert AnalysisPolicy().queue_rules.forget_after >= 2 * AlertRule().limit(longest_cycle)


def test_default_policies_agree_on_how_late_an_event_may_be() -> None:
    assert AnalysisPolicy().settling_time > IngestionPolicy().max_delay
