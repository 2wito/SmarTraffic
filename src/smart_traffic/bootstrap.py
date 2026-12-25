"""Connects the use cases to the database."""

from dataclasses import dataclass
from typing import Final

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
from smart_traffic.infrastructure.sql.alert_repository import SqlAlertRepository
from smart_traffic.infrastructure.sql.congestion_repository import SqlCongestionRepository
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.green_period_repository import (
    SqlGreenPeriodRepository,
)
from smart_traffic.infrastructure.sql.junction_repository import SqlJunctionRepository
from smart_traffic.infrastructure.sql.road_link_repository import SqlRoadLinkRepository
from smart_traffic.infrastructure.sql.sensor_event_repository import (
    SqlSensorEventRepository,
)

INGESTION_POLICY: Final = IngestionPolicy()
ANALYSIS_POLICY: Final = AnalysisPolicy()


@dataclass(frozen=True, slots=True)
class Application:
    """The parts of the system that its entry points use."""

    junctions: JunctionRepository
    roads: RoadLinkRepository
    congestion: CongestionRepository
    alerts: AlertRepository
    ingestion: IngestionService
    analysis: AnalysisService


def build_application(
    database: Database,
    clock: Clock,
    ingestion_policy: IngestionPolicy = INGESTION_POLICY,
    analysis_policy: AnalysisPolicy = ANALYSIS_POLICY,
) -> Application:
    """Build the services on top of a database with the latest schema."""
    junctions = SqlJunctionRepository(database)
    events = SqlSensorEventRepository(database)
    congestion = SqlCongestionRepository(database)
    alerts = SqlAlertRepository(database)
    return Application(
        junctions=junctions,
        roads=SqlRoadLinkRepository(database),
        congestion=congestion,
        alerts=alerts,
        ingestion=IngestionService(junctions, events, clock, ingestion_policy),
        analysis=AnalysisService(
            junctions,
            events,
            congestion,
            SqlGreenPeriodRepository(database),
            alert_monitor=AlertMonitor(alerts, AlertRule()),
            clock=clock,
            model=CongestionModel(),
            policy=analysis_policy,
        ),
    )


def build_control(database: Database, clock: Clock, policy: ControlPolicy) -> SignalControlService:
    """Build the signal control for the junctions that are already stored.

    It communicates with the other services only through the database, so it can
    also run as a process of its own.
    """
    events = SqlSensorEventRepository(database)
    return SignalControlService(
        SqlJunctionRepository(database),
        events,
        SqlCongestionRepository(database),
        SqlAlertRepository(database),
        SqlGreenPeriodRepository(database),
        forecast=ArrivalForecast(SqlRoadLinkRepository(database), events),
        clock=clock,
        policy=policy,
    )


def build_overview(database: Database, clock: Clock) -> OverviewService:
    """Build the read-only view of all results."""
    return OverviewService(
        SqlJunctionRepository(database),
        SqlCongestionRepository(database),
        SqlAlertRepository(database),
        SqlGreenPeriodRepository(database),
        forecast=ArrivalForecast(
            SqlRoadLinkRepository(database), SqlSensorEventRepository(database)
        ),
        clock=clock,
    )
