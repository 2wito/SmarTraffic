from collections.abc import Callable
from datetime import UTC, timedelta

from smart_traffic.application.ingestion import (
    IngestionPolicy,
    IngestionResult,
    IngestionService,
)
from smart_traffic.domain.identifiers import EventId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.infrastructure.clock import ReliableClock
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.junction_repository import SqlJunctionRepository
from smart_traffic.infrastructure.sql.sensor_event_repository import (
    SqlSensorEventRepository,
)


def test_event_travels_from_the_sensor_to_the_database(
    database: Database, make_junction: Callable[..., Junction]
) -> None:
    junction = make_junction()
    junctions = SqlJunctionRepository(database)
    junctions.add(junction)
    events = SqlSensorEventRepository(database)
    clock = ReliableClock()
    service = IngestionService(junctions, events, clock, IngestionPolicy())
    now = clock.now()
    event = SensorEvent(
        EventId("e1"),
        junction.junction_id,
        MovementId("north_left"),
        SensorEventType.VEHICLE_ARRIVED,
        now,
    )

    assert now.tzinfo is UTC
    assert service.ingest(event) is IngestionResult.ACCEPTED
    assert service.ingest(event) is IngestionResult.DUPLICATE
    stored = events.list_between(junction.junction_id, now, now + timedelta(seconds=1))
    assert stored == [event]
