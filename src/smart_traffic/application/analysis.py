"""Use case: measure the traffic of a junction and score its congestion."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from smart_traffic.application.alerting import AlertMonitor
from smart_traffic.application.ports import (
    Clock,
    CongestionRepository,
    JunctionRepository,
    SensorEventRepository,
)
from smart_traffic.domain.congestion import JunctionCongestion, TrafficMeasurement
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.domain.vehicle_queue import VehicleQueue

ONE_MINUTE = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class AnalysisPolicy:
    """Time windows of the analysis.

    Attributes:
        flow_window: Period over which the arrival rate is averaged.
        forget_after: Longest believable wait. An older vehicle is assumed to
            have left without being detected. It must be well above the limit of
            the alerts, or a blocked road would look empty.
        settling_time: Age at which no more late events are expected. It must be
            longer than the ``max_delay`` allowed by the ingestion.
        startup_history: How far back to read events when the service starts.
    """

    flow_window: timedelta = timedelta(minutes=2)
    forget_after: timedelta = timedelta(hours=1)
    settling_time: timedelta = timedelta(seconds=70)
    startup_history: timedelta = timedelta(hours=2)

    def __post_init__(self) -> None:
        if min(self.flow_window, self.forget_after, self.settling_time) <= timedelta(0):
            raise ValueError("analysis windows must be positive")
        if self.startup_history < max(self.settling_time, self.forget_after):
            raise ValueError("startup_history must cover settling_time and forget_after")


@dataclass(frozen=True, slots=True)
class _Checkpoint:
    """Queues at a time in the past that late events can no longer change."""

    taken_at: datetime
    queues: Mapping[MovementId, VehicleQueue]


class AnalysisService:
    """Scores junctions from their sensor events and watches for abnormal waits.

    The event log is the source of truth. Queues depend on the whole history, so
    the service remembers them at a recent checkpoint and replays only the events
    after it. The checkpoint lives in memory and is rebuilt after a restart.

    An instance is not thread-safe.
    """

    def __init__(  # noqa: PLR0913
        self,
        junctions: JunctionRepository,
        events: SensorEventRepository,
        congestion: CongestionRepository,
        *,
        alert_monitor: AlertMonitor,
        clock: Clock,
        model: CongestionModel,
        policy: AnalysisPolicy,
    ) -> None:
        self._junctions = junctions
        self._events = events
        self._congestion = congestion
        self._alert_monitor = alert_monitor
        self._clock = clock
        self._model = model
        self._policy = policy
        self._checkpoints: dict[JunctionId, _Checkpoint] = {}

    def analyze_all(self) -> list[JunctionCongestion]:
        """Score every junction, most congested first."""
        results = [self._analyze(junction) for junction in self._junctions.list_all()]
        return sorted(results, key=lambda result: result.load, reverse=True)

    def analyze(self, junction_id: JunctionId) -> JunctionCongestion:
        """Score one junction now and store the result."""
        return self._analyze(self._junctions.get(junction_id))

    def _analyze(self, junction: Junction) -> JunctionCongestion:
        now = self._clock.now()
        checkpoint = self._advance_checkpoint(junction, now)
        queues = self._replay(junction.junction_id, checkpoint, now)
        measurements = self._measure(junction.junction_id, queues, now)
        result = self._model.assess(junction, measurements, now)
        self._congestion.add(result)
        self._alert_monitor.update(junction, queues, now)
        return result

    def _measure(
        self, junction_id: JunctionId, queues: Mapping[MovementId, VehicleQueue], now: datetime
    ) -> dict[MovementId, TrafficMeasurement]:
        window = self._policy.flow_window
        recent = _by_movement(self._events.list_between(junction_id, now - window, now))
        return {
            movement_id: TrafficMeasurement(
                queue_length=len(queue),
                longest_wait=queue.longest_wait(now),
                flow_per_minute=_count_arrivals(recent[movement_id]) / (window / ONE_MINUTE),
            )
            for movement_id, queue in queues.items()
        }

    def _advance_checkpoint(self, junction: Junction, now: datetime) -> _Checkpoint:
        checkpoint = self._checkpoints.get(junction.junction_id)
        if checkpoint is None:
            checkpoint = _Checkpoint(
                taken_at=now - self._policy.startup_history,
                queues={movement.movement_id: VehicleQueue() for movement in junction.movements},
            )
        settled_at = now - self._policy.settling_time
        if settled_at > checkpoint.taken_at:
            queues = self._replay(junction.junction_id, checkpoint, settled_at)
            checkpoint = _Checkpoint(settled_at, queues)
        self._checkpoints[junction.junction_id] = checkpoint
        return checkpoint

    def _replay(
        self, junction_id: JunctionId, checkpoint: _Checkpoint, until: datetime
    ) -> dict[MovementId, VehicleQueue]:
        events = _by_movement(self._events.list_between(junction_id, checkpoint.taken_at, until))
        return {
            movement_id: queue.replay(events[movement_id], until, self._policy.forget_after)
            for movement_id, queue in checkpoint.queues.items()
        }


def _by_movement(events: Iterable[SensorEvent]) -> defaultdict[MovementId, list[SensorEvent]]:
    grouped: defaultdict[MovementId, list[SensorEvent]] = defaultdict(list)
    for event in events:
        grouped[event.movement_id].append(event)
    return grouped


def _count_arrivals(events: Iterable[SensorEvent]) -> int:
    return sum(event.event_type is SensorEventType.VEHICLE_ARRIVED for event in events)
