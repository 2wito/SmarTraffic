"""Connects the use cases to their SQLite implementations."""

import sqlite3
from dataclasses import dataclass

from smart_traffic.application.alerting import AlertMonitor
from smart_traffic.application.analysis import AnalysisPolicy, AnalysisService
from smart_traffic.application.control import ControlPolicy, SignalControlService
from smart_traffic.application.forecast import ArrivalForecast
from smart_traffic.application.ingestion import IngestionPolicy, IngestionService
from smart_traffic.application.overview import OverviewService
from smart_traffic.application.ports import (
    AlertRepository,
    Clock,
    CongestionRepository,
    JunctionRepository,
    RoadLinkRepository,
)
from smart_traffic.domain.alert import AlertRule
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.infrastructure.sqlite.alert_repository import SqliteAlertRepository
from smart_traffic.infrastructure.sqlite.congestion_repository import SqliteCongestionRepository
from smart_traffic.infrastructure.sqlite.green_period_repository import (
    SqliteGreenPeriodRepository,
)
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository
from smart_traffic.infrastructure.sqlite.road_link_repository import SqliteRoadLinkRepository
from smart_traffic.infrastructure.sqlite.schema import migrate
from smart_traffic.infrastructure.sqlite.sensor_event_repository import (
    SqliteSensorEventRepository,
)


@dataclass(frozen=True, slots=True)
class Application:
    """The parts of the system that its entry points use."""

    junctions: JunctionRepository
    roads: RoadLinkRepository
    congestion: CongestionRepository
    alerts: AlertRepository
    ingestion: IngestionService
    analysis: AnalysisService


def build_application(connection: sqlite3.Connection, clock: Clock) -> Application:
    """Prepare the database and build the services on top of it."""
    migrate(connection)
    junctions = SqliteJunctionRepository(connection)
    events = SqliteSensorEventRepository(connection)
    congestion = SqliteCongestionRepository(connection)
    alerts = SqliteAlertRepository(connection)
    return Application(
        junctions=junctions,
        roads=SqliteRoadLinkRepository(connection),
        congestion=congestion,
        alerts=alerts,
        ingestion=IngestionService(junctions, events, clock, IngestionPolicy()),
        analysis=AnalysisService(
            junctions,
            events,
            congestion,
            SqliteGreenPeriodRepository(connection),
            alert_monitor=AlertMonitor(alerts, AlertRule()),
            clock=clock,
            model=CongestionModel(),
            policy=AnalysisPolicy(),
        ),
    )


def build_control(
    connection: sqlite3.Connection, clock: Clock, policy: ControlPolicy
) -> SignalControlService:
    """Build the signal control for the junctions that are already stored.

    It communicates with the other services only through the database, so it can
    also run as a process of its own.
    """
    events = SqliteSensorEventRepository(connection)
    return SignalControlService(
        SqliteJunctionRepository(connection),
        events,
        SqliteCongestionRepository(connection),
        SqliteAlertRepository(connection),
        SqliteGreenPeriodRepository(connection),
        forecast=ArrivalForecast(SqliteRoadLinkRepository(connection), events),
        clock=clock,
        policy=policy,
    )


def build_overview(connection: sqlite3.Connection, clock: Clock) -> OverviewService:
    """Build the read-only view of all results."""
    return OverviewService(
        SqliteJunctionRepository(connection),
        SqliteCongestionRepository(connection),
        SqliteAlertRepository(connection),
        SqliteGreenPeriodRepository(connection),
        forecast=ArrivalForecast(
            SqliteRoadLinkRepository(connection), SqliteSensorEventRepository(connection)
        ),
        clock=clock,
    )
