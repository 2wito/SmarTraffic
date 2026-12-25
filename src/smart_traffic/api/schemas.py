"""The JSON that the API returns. Clients depend on it, so change it with care."""

from datetime import datetime
from typing import Self

from pydantic import AwareDatetime, BaseModel

from smart_traffic.application.overview import JunctionStatus
from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.congestion import CongestionLevel, CongestionScore, MovementCongestion
from smart_traffic.domain.movement import Direction, Movement, Turn


class ScoreView(BaseModel):
    """A score from 1 to 10, rounded for display."""

    value: float
    level: CongestionLevel

    @classmethod
    def of(cls, score: CongestionScore) -> Self:
        """Convert from the domain."""
        return cls(value=score.rounded, level=score.level)


class MovementView(BaseModel):
    """One movement and its latest measurement."""

    id: str
    direction: Direction
    turn: Turn
    queue_capacity: int
    score: ScoreView
    queue_length: int
    longest_wait_seconds: float
    flow_per_minute: float

    @classmethod
    def of(cls, movement: Movement, congestion: MovementCongestion) -> Self:
        """Convert from the domain."""
        measurement = congestion.measurement
        return cls(
            id=movement.movement_id,
            direction=movement.direction,
            turn=movement.turn,
            queue_capacity=movement.queue_capacity,
            score=ScoreView.of(congestion.score),
            queue_length=measurement.queue_length,
            longest_wait_seconds=measurement.longest_wait.total_seconds(),
            flow_per_minute=measurement.flow_per_minute,
        )


class AlertView(BaseModel):
    """An active alert."""

    movement_id: str
    direction: Direction
    turn: Turn
    kind: AlertKind
    started_at: AwareDatetime

    @classmethod
    def of(cls, alert: Alert, movement: Movement) -> Self:
        """Convert from the domain."""
        return cls(
            movement_id=alert.movement_id,
            direction=movement.direction,
            turn=movement.turn,
            kind=alert.kind,
            started_at=alert.started_at,
        )


class CongestionView(BaseModel):
    """The latest analysis of a junction."""

    measured_at: AwareDatetime
    score: ScoreView
    movements: list[MovementView]
    first_priority: str | None
    """Movement that needs a green light most, or null if no vehicle waits."""


class JunctionView(BaseModel):
    """One junction. ``congestion`` is null until the first analysis."""

    id: str
    name: str
    congestion: CongestionView | None
    alerts: list[AlertView]

    @classmethod
    def of(cls, status: JunctionStatus) -> Self:
        """Convert from the domain."""
        junction = status.junction
        return cls(
            id=junction.junction_id,
            name=junction.name,
            congestion=_congestion_view(status),
            alerts=[
                AlertView.of(alert, junction.get_movement(alert.movement_id))
                for alert in status.alerts
            ],
        )


class StatusResponse(BaseModel):
    """Everything the dashboard shows."""

    now: AwareDatetime
    speed: float
    """How many times faster than real time the system runs."""
    junctions: list[JunctionView]

    @classmethod
    def of(cls, statuses: list[JunctionStatus], now: datetime, speed: float) -> Self:
        """Convert from the domain."""
        return cls(now=now, speed=speed, junctions=[JunctionView.of(item) for item in statuses])


class HealthResponse(BaseModel):
    """Whether new measurements are being produced."""

    healthy: bool


def _congestion_view(status: JunctionStatus) -> CongestionView | None:
    congestion = status.congestion
    if congestion is None:
        return None
    waiting = [item for item in congestion.by_priority if item.measurement.queue_length > 0]
    return CongestionView(
        measured_at=congestion.measured_at,
        score=ScoreView.of(congestion.score),
        movements=[
            MovementView.of(status.junction.get_movement(item.movement_id), item)
            for item in congestion.movements
        ],
        first_priority=waiting[0].movement_id if waiting else None,
    )
