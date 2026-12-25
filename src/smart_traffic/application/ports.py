"""Interfaces that the use cases need and the infrastructure implements."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from smart_traffic.domain.alert import Alert
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.domain.identifiers import JunctionId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent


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
        """Return every junction, ordered by identifier."""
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
        self, junction_id: JunctionId, start: datetime, end: datetime
    ) -> Sequence[SensorEvent]:
        """Return the events with ``start <= occurred_at < end``, oldest first."""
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
