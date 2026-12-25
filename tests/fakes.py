"""In-memory implementations of the application ports."""

from collections.abc import Sequence
from datetime import datetime

from smart_traffic.application.errors import UnknownJunctionError
from smart_traffic.domain.alert import Alert
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.domain.identifiers import EventId, JunctionId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


class InMemoryJunctions:
    def __init__(self, *junctions: Junction) -> None:
        self._by_id = {junction.junction_id: junction for junction in junctions}

    def add(self, junction: Junction) -> None:
        self._by_id[junction.junction_id] = junction

    def get(self, junction_id: JunctionId) -> Junction:
        try:
            return self._by_id[junction_id]
        except KeyError:
            raise UnknownJunctionError(junction_id) from None

    def list_all(self) -> Sequence[Junction]:
        return list(self._by_id.values())


class InMemoryEvents:
    def __init__(self) -> None:
        self.stored: dict[tuple[JunctionId, EventId], SensorEvent] = {}
        self.oldest_start_requested: datetime | None = None

    def add(self, event: SensorEvent) -> bool:
        key = (event.junction_id, event.event_id)
        return self.stored.setdefault(key, event) is event

    def list_between(
        self, junction_id: JunctionId, start: datetime, end: datetime
    ) -> Sequence[SensorEvent]:
        self.oldest_start_requested = min(start, self.oldest_start_requested or start)
        matching = [
            event
            for event in self.stored.values()
            if event.junction_id == junction_id and start <= event.occurred_at < end
        ]
        return sorted(matching, key=lambda event: event.occurred_at)


class InMemoryCongestion:
    def __init__(self) -> None:
        self.stored: list[JunctionCongestion] = []

    def add(self, congestion: JunctionCongestion) -> None:
        self.stored.append(congestion)

    def get_latest(self, junction_id: JunctionId) -> JunctionCongestion | None:
        matching = [item for item in self.stored if item.junction_id == junction_id]
        return max(matching, key=lambda item: item.measured_at, default=None)


class InMemoryAlerts:
    def __init__(self) -> None:
        self.active: list[Alert] = []
        self.resolved: list[tuple[Alert, datetime]] = []

    def open(self, alert: Alert) -> None:
        self.active.append(alert)

    def resolve(self, alert: Alert, resolved_at: datetime) -> None:
        self.active.remove(alert)
        self.resolved.append((alert, resolved_at))

    def list_active(self, junction_id: JunctionId) -> Sequence[Alert]:
        return [alert for alert in self.active if alert.junction_id == junction_id]
