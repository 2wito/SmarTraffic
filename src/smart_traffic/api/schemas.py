"""The JSON that the API returns. Clients depend on it, so change it with care."""

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from smart_traffic.api.system import LiveSettings
from smart_traffic.application.city import CityPart
from smart_traffic.application.forecast import Platoon
from smart_traffic.application.overview import JunctionStatus
from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.congestion import CongestionLevel, CongestionScore, MovementCongestion
from smart_traffic.domain.identifiers import JunctionId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import GreenPeriod, Light, SignalMode
from smart_traffic.domain.movement import Direction, Movement, Turn

SLOWEST_SPEED: Final = 1
FASTEST_SPEED: Final = 10
LARGEST_QUEUE_CHANGE: Final = 20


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


class SignalView(BaseModel):
    """The light of the movements that go now. All other movements see red."""

    movements: list[str]
    light: Light
    mode: SignalMode
    seconds_left: float | None
    """Time until the green ends, or null if the light is not green."""

    @classmethod
    def of(cls, green: GreenPeriod, junction: Junction, now: datetime) -> Self:
        """Convert from the domain."""
        phase = next(item for item in junction.phases if item.phase_id == green.phase_id)
        light = green.light_at(now, junction.timing)
        left = (green.ends_at - now).total_seconds() if light is Light.GREEN else None
        return cls(
            movements=sorted(phase.movement_ids), light=light, mode=green.mode, seconds_left=left
        )


class PlatoonView(BaseModel):
    """Vehicles on their way from another junction."""

    movement: str
    from_name: str
    vehicles: int
    seconds_until_first: float

    @classmethod
    def of(cls, platoon: Platoon, now: datetime, names: Mapping[JunctionId, str]) -> Self:
        """Convert from the domain."""
        first = max(platoon.arrivals[0] - now, timedelta(0))
        return cls(
            movement=platoon.link.to_movement,
            from_name=names[platoon.link.from_junction],
            vehicles=math.ceil(platoon.size),
            seconds_until_first=first.total_seconds(),
        )


class JunctionView(BaseModel):
    """One junction. ``congestion`` and ``signal`` are null until they exist."""

    id: str
    name: str
    congestion: CongestionView | None
    alerts: list[AlertView]
    signal: SignalView | None
    approaching: list[PlatoonView]

    @classmethod
    def of(cls, status: JunctionStatus, now: datetime, names: Mapping[JunctionId, str]) -> Self:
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
            signal=SignalView.of(status.green, junction, now) if status.green else None,
            approaching=[PlatoonView.of(item, now, names) for item in status.platoons],
        )


class SettingsView(BaseModel):
    """The current settings."""

    speed: float
    smart_lights: bool
    green_wave: bool

    @classmethod
    def of(cls, settings: LiveSettings) -> Self:
        """Convert from the running system."""
        return cls(
            speed=settings.speed,
            smart_lights=settings.smart_lights,
            green_wave=settings.green_wave,
        )


class SettingsChange(BaseModel):
    """New values. What is left out stays as it is."""

    model_config = ConfigDict(extra="forbid", strict=True)

    speed: Annotated[float, Field(ge=SLOWEST_SPEED, le=FASTEST_SPEED)] | None = None
    smart_lights: bool | None = None
    green_wave: bool | None = None


class QueueChange(BaseModel):
    """Vehicles to add to a queue, or to remove from it if negative."""

    model_config = ConfigDict(extra="forbid", strict=True)

    change: Annotated[int, Field(ge=-LARGEST_QUEUE_CHANGE, le=LARGEST_QUEUE_CHANGE)]


class QueueChangeResponse(BaseModel):
    """The change that was possible."""

    changed: int


class StatusResponse(BaseModel):
    """Everything the dashboard shows."""

    real_now: AwareDatetime
    now: AwareDatetime
    """The simulated time, to which all other times refer."""
    settings: SettingsView
    stopped_parts: list[CityPart]
    """Parts of the system that do not work right now."""
    junctions: list[JunctionView]

    @classmethod
    def of(
        cls,
        statuses: list[JunctionStatus],
        *,
        real_now: datetime,
        now: datetime,
        settings: LiveSettings,
        stopped_parts: Sequence[CityPart],
    ) -> Self:
        """Convert from the domain."""
        names = {item.junction.junction_id: item.junction.name for item in statuses}
        return cls(
            real_now=real_now,
            now=now,
            settings=SettingsView.of(settings),
            stopped_parts=list(stopped_parts),
            junctions=[JunctionView.of(item, now, names) for item in statuses],
        )


class HealthResponse(BaseModel):
    """Whether everything works."""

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
