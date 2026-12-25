"""In-memory implementations of the application ports."""

from collections.abc import Sequence
from datetime import datetime

from smart_traffic.application.errors import UnknownJunctionError
from smart_traffic.domain.alert import Alert
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.domain.identifiers import EventId, JunctionId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import GreenPeriod
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType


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
        self,
        junction_id: JunctionId,
        start: datetime,
        end: datetime,
        only: SensorEventType | None = None,
    ) -> Sequence[SensorEvent]:
        self.oldest_start_requested = min(start, self.oldest_start_requested or start)
        matching = [
            event
            for event in self.stored.values()
            if event.junction_id == junction_id
            and start <= event.occurred_at < end
            and only in {None, event.event_type}
        ]
        return sorted(matching, key=lambda event: event.occurred_at)

    def get_latest_time(self, junction_id: JunctionId) -> datetime | None:
        times = [e.occurred_at for e in self.stored.values() if e.junction_id == junction_id]
        return max(times, default=None)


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

    def count(self) -> int:
        return len(self.active) + len(self.resolved)


class InMemoryGreens:
    def __init__(self) -> None:
        self.stored: dict[tuple[JunctionId, datetime], GreenPeriod] = {}

    def save(self, period: GreenPeriod) -> None:
        self.stored[period.junction_id, period.started_at] = period

    def list_between(
        self, junction_id: JunctionId, start: datetime, end: datetime
    ) -> Sequence[GreenPeriod]:
        matching = [
            item
            for item in self.stored.values()
            if item.junction_id == junction_id and item.started_at < end and item.ends_at > start
        ]
        return sorted(matching, key=lambda item: item.started_at)

    def get_latest(self, junction_id: JunctionId) -> GreenPeriod | None:
        matching = [item for item in self.stored.values() if item.junction_id == junction_id]
        return matching[-1] if matching else None


class InMemoryRoads:
    def __init__(self, *links: RoadLink) -> None:
        self._links = list(links)

    def add(self, link: RoadLink) -> None:
        self._links.append(link)

    def list_all(self) -> Sequence[RoadLink]:
        return self._links
