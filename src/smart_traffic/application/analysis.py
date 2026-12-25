"""Use case: measure the traffic of a junction and score its congestion."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from smart_traffic.application.alerting import AlertMonitor
from smart_traffic.application.ports import (
    Clock,
    CongestionRepository,
    GreenPeriodRepository,
    JunctionRepository,
    SensorEventRepository,
)
from smart_traffic.domain.congestion import JunctionCongestion, TrafficMeasurement
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.domain.vehicle_queue import QueueRules, VehicleQueue

ONE_MINUTE = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class AnalysisPolicy:
    """Time windows of the analysis.

    Attributes:
        flow_window: Period over which the arrival rate is averaged.
        queue_rules: How to correct the queues for vehicles that sensors missed. The
            longest believable wait must be well above the limit of the alerts, or a
            blocked road would look empty.
        settling_time: Age at which no more late events are expected. It must be
            longer than the ``max_delay`` allowed by the ingestion.
        startup_history: How far back to read events when the service starts.
    """

    flow_window: timedelta = timedelta(minutes=2)
    queue_rules: QueueRules = field(default_factory=QueueRules)
    settling_time: timedelta = timedelta(seconds=70)
    startup_history: timedelta = timedelta(hours=2)

    def __post_init__(self) -> None:
        if min(self.flow_window, self.settling_time) <= timedelta(0):
            raise ValueError("analysis windows must be positive")
        if self.startup_history < max(self.settling_time, self.queue_rules.forget_after):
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
        greens: GreenPeriodRepository,
        *,
        alert_monitor: AlertMonitor,
        clock: Clock,
        model: CongestionModel,
        policy: AnalysisPolicy,
    ) -> None:
        self._junctions = junctions
        self._events = events
        self._congestion = congestion
        self._greens = greens
        self._alert_monitor = alert_monitor
        self._clock = clock
        self._model = model
        self._policy = policy
        self._checkpoints: dict[JunctionId, _Checkpoint] = {}

    def analyze_all(self, *, update_alerts: bool = True) -> list[JunctionCongestion]:
        """Score every junction, most congested first.

        Args:
            update_alerts: Must be false while events are known to be missing. Every
                queue then looks stuck, so alerts neither open nor close.
        """
        results = [
            self._analyze(junction, update_alerts=update_alerts)
            for junction in self._junctions.list_all()
        ]
        return sorted(results, key=lambda result: result.load, reverse=True)

    def analyze(self, junction_id: JunctionId) -> JunctionCongestion:
        """Score one junction now and store the result."""
        return self._analyze(self._junctions.get(junction_id), update_alerts=True)

    def _analyze(self, junction: Junction, *, update_alerts: bool) -> JunctionCongestion:
        now = self._clock.now()
        checkpoint = self._advance_checkpoint(junction, now)
        queues = self._replay(junction, checkpoint, now)
        measurements = self._measure(junction.junction_id, queues, now)
        result = self._model.assess(junction, measurements, now)
        self._congestion.add(result)
        if update_alerts:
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
            queues = self._replay(junction, checkpoint, settled_at)
            checkpoint = _Checkpoint(settled_at, queues)
        self._checkpoints[junction.junction_id] = checkpoint
        return checkpoint

    def _replay(
        self, junction: Junction, checkpoint: _Checkpoint, until: datetime
    ) -> dict[MovementId, VehicleQueue]:
        start, junction_id = checkpoint.taken_at, junction.junction_id
        events = _by_movement(self._events.list_between(junction_id, start, until))
        greens: defaultdict[MovementId, list[tuple[datetime, datetime]]] = defaultdict(list)
        # A light that ended just before the checkpoint cannot matter any more.
        for green in self._greens.list_between(junction_id, start, until):
            for movement_id in junction.get_phase(green.phase_id).movement_ids:
                greens[movement_id].append((green.started_at, green.ends_at))
        rules = self._policy.queue_rules
        return {
            movement_id: queue.replay(events[movement_id], until, rules, greens[movement_id])
            for movement_id, queue in checkpoint.queues.items()
        }


def _by_movement(events: Iterable[SensorEvent]) -> defaultdict[MovementId, list[SensorEvent]]:
    grouped: defaultdict[MovementId, list[SensorEvent]] = defaultdict(list)
    for event in events:
        grouped[event.movement_id].append(event)
    return grouped


def _count_arrivals(events: Iterable[SensorEvent]) -> int:
    return sum(event.event_type is SensorEventType.VEHICLE_ARRIVED for event in events)
