"""Interfaces that the use cases need and the infrastructure implements."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from smart_traffic.domain.alert import Alert
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.domain.identifiers import JunctionId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import GreenPeriod
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType


class Clock(Protocol):
    """Source of the current time, replaceable in tests and simulations."""

    def now(self) -> datetime:
        """Return the current time with a time zone."""
        ...


class JunctionRepository(Protocol):
    """Storage of the configured junctions."""

    def add(self, junction: Junction) -> None:
        """Store a junction, or raise ``JunctionAlreadyExistsError``."""
        ...

    def get(self, junction_id: JunctionId) -> Junction:
        """Return the junction, or raise ``UnknownJunctionError``."""
        ...

    def list_all(self) -> Sequence[Junction]:
        """Return every junction, in the order in which they were added."""
        ...


class SensorEventRepository(Protocol):
    """Append-only storage of sensor events."""

    def add(self, event: SensorEvent) -> bool:
        """Store the event and return whether it was new.

        An event is recognised by its junction and event identifiers. The first
        version stored wins, and the check is atomic across processes.
        """
        ...

    def list_between(
        self,
        junction_id: JunctionId,
        start: datetime,
        end: datetime,
        only: SensorEventType | None = None,
    ) -> Sequence[SensorEvent]:
        """Return the events with ``start <= occurred_at < end``, oldest first.

        Args:
            junction_id: Junction whose events are returned.
            start: Earliest time.
            end: Time before which the events occurred.
            only: Return only events of this type.
        """
        ...

    def get_latest_time(self, junction_id: JunctionId) -> datetime | None:
        """Return when the newest event occurred, or ``None`` if there is none."""
        ...


class CongestionRepository(Protocol):
    """History of the congestion measured in each junction."""

    def add(self, congestion: JunctionCongestion) -> None:
        """Store one result of the analysis."""
        ...

    def get_latest(self, junction_id: JunctionId) -> JunctionCongestion | None:
        """Return the most recent result, or ``None`` before the first analysis."""
        ...


class AlertRepository(Protocol):
    """History of the alerts, with at most one active alert per movement."""

    def open(self, alert: Alert) -> None:
        """Store an active alert. Ignored if the movement already has one."""
        ...

    def resolve(self, alert: Alert, resolved_at: datetime) -> None:
        """Mark an active alert as over. Ignored if it is not active."""
        ...

    def list_active(self, junction_id: JunctionId) -> Sequence[Alert]:
        """Return the active alerts of the junction, longest running first."""
        ...

    def count(self) -> int:
        """Return how many alerts were ever raised, in all junctions."""
        ...


class GreenPeriodRepository(Protocol):
    """History of the green lights."""

    def save(self, period: GreenPeriod) -> None:
        """Store a green light, or its new end if it was already stored."""
        ...

    def list_between(
        self, junction_id: JunctionId, start: datetime, end: datetime
    ) -> Sequence[GreenPeriod]:
        """Return the lights that were green between the times, oldest first."""
        ...

    def get_latest(self, junction_id: JunctionId) -> GreenPeriod | None:
        """Return the light that was stored last, or ``None`` before the first."""
        ...


class RoadLinkRepository(Protocol):
    """Storage of the roads between junctions."""

    def add(self, link: RoadLink) -> None:
        """Store a road. Both of its junctions must exist."""
        ...

    def list_all(self) -> Sequence[RoadLink]:
        """Return every road, in the order in which they were added."""
        ...
