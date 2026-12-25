"""Connects the use cases to their SQLite implementations."""

import sqlite3
from dataclasses import dataclass

from smart_traffic.application.alerting import AlertMonitor
from smart_traffic.application.analysis import AnalysisPolicy, AnalysisService
from smart_traffic.application.ingestion import IngestionPolicy, IngestionService
from smart_traffic.application.ports import (
    AlertRepository,
    Clock,
    CongestionRepository,
    JunctionRepository,
)
from smart_traffic.domain.alert import AlertRule
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.infrastructure.sqlite.alert_repository import SqliteAlertRepository
from smart_traffic.infrastructure.sqlite.congestion_repository import SqliteCongestionRepository
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository
from smart_traffic.infrastructure.sqlite.schema import migrate
from smart_traffic.infrastructure.sqlite.sensor_event_repository import (
    SqliteSensorEventRepository,
)


@dataclass(frozen=True, slots=True)
class Application:
    """The parts of the system that its entry points use."""

    junctions: JunctionRepository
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
        congestion=congestion,
        alerts=alerts,
        ingestion=IngestionService(junctions, events, clock, IngestionPolicy()),
        analysis=AnalysisService(
            junctions,
            events,
            congestion,
            alert_monitor=AlertMonitor(alerts, AlertRule()),
            clock=clock,
            model=CongestionModel(),
            policy=AnalysisPolicy(),
        ),
    )
