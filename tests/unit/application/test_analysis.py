from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.builders import timing
from tests.fakes import (
    FakeClock,
    InMemoryAlerts,
    InMemoryCongestion,
    InMemoryEvents,
    InMemoryGreens,
    InMemoryJunctions,
)

from smart_traffic.application.alerting import AlertMonitor
from smart_traffic.application.analysis import AnalysisPolicy, AnalysisService
from smart_traffic.application.errors import UnknownJunctionError
from smart_traffic.domain.alert import AlertKind, AlertRule
from smart_traffic.domain.congestion import TrafficMeasurement
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import GreenPeriod, SignalMode
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.domain.signal import Phase
from smart_traffic.domain.vehicle_queue import QueueRules

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
ARRIVED = SensorEventType.VEHICLE_ARRIVED
DEPARTED = SensorEventType.VEHICLE_DEPARTED
NORTH, SOUTH = MovementId("north"), MovementId("south")
J1, J2 = JunctionId("j1"), JunctionId("j2")
POLICY = AnalysisPolicy(queue_rules=QueueRules(forget_after=timedelta(minutes=15)))


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)


def small_junction(junction_id: JunctionId) -> Junction:
    return Junction(
        junction_id,
        "Main",
        [
            Movement(NORTH, Direction.NORTH, Turn.STRAIGHT_OR_RIGHT, 20, 30.0),
            Movement(SOUTH, Direction.SOUTH, Turn.STRAIGHT_OR_RIGHT, 20, 30.0),
        ],
        [Phase(PhaseId("ns"), [NORTH, SOUTH])],
        timing(40, 10, 60, 4, 1),
    )


@dataclass
class World:
    """A junction whose clock and sensors are controlled by the test."""

    clock: FakeClock = field(default_factory=lambda: FakeClock(START))
    events: InMemoryEvents = field(default_factory=InMemoryEvents)
    congestion: InMemoryCongestion = field(default_factory=InMemoryCongestion)
    greens: InMemoryGreens = field(default_factory=InMemoryGreens)
    alerts: InMemoryAlerts = field(default_factory=InMemoryAlerts)
    ids: "count[int]" = field(default_factory=count)

    def start_service(self) -> AnalysisService:
        junctions = InMemoryJunctions(small_junction(J1), small_junction(J2))
        return AnalysisService(
            junctions,
            self.events,
            self.congestion,
            self.greens,
            alert_monitor=AlertMonitor(self.alerts, AlertRule()),
            clock=self.clock,
            model=CongestionModel(),
            policy=POLICY,
        )

    def record(
        self,
        event_type: SensorEventType,
        at: float,
        movement_id: MovementId = NORTH,
        junction_id: JunctionId = J1,
    ) -> None:
        event_id = EventId(f"e{next(self.ids)}")
        occurred_at = START + seconds(at)
        self.events.add(SensorEvent(event_id, junction_id, movement_id, event_type, occurred_at))

    def add_green(self, start: float, end: float) -> None:
        """Give both directions a green light."""
        times = (START + seconds(start), START + seconds(end))
        self.greens.save(GreenPeriod(J1, PhaseId("ns"), *times, SignalMode.FIXED))

    def measure(self, service: AnalysisService, at: float) -> TrafficMeasurement:
        """Analyse at the given time and return the measurement of the north."""
        self.clock.current = START + seconds(at)
        return service.analyze(J1).movements[0].measurement


@pytest.fixture
def world() -> World:
    return World()


def test_quiet_junction_scores_one(world: World) -> None:
    assert world.start_service().analyze(J1).score.value == 1


def test_queue_wait_and_flow_are_measured_per_movement(world: World) -> None:
    world.record(ARRIVED, at=0)
    world.record(ARRIVED, at=10)
    world.record(DEPARTED, at=20)
    world.record(ARRIVED, at=5, movement_id=SOUTH)
    world.clock.current = START + seconds(30)

    north, south = world.start_service().analyze(J1).movements

    assert north.measurement == TrafficMeasurement(1, seconds(20), 1.0)
    assert south.measurement == TrafficMeasurement(1, seconds(25), 0.5)


def test_result_is_stored(world: World) -> None:
    result = world.start_service().analyze(J1)

    assert world.congestion.get_latest(J1) == result


def test_unknown_junction_is_reported(world: World) -> None:
    with pytest.raises(UnknownJunctionError):
        world.start_service().analyze(JunctionId("ghost"))


def test_most_congested_junction_comes_first(world: World) -> None:
    world.record(ARRIVED, at=0, junction_id=J2)
    world.clock.current = START + seconds(1)

    results = world.start_service().analyze_all()

    assert [result.junction_id for result in results] == [J2, J1]
    assert len(world.congestion.stored) == 2


def test_vehicle_waiting_since_before_the_checkpoint_is_still_counted(world: World) -> None:
    service = world.start_service()
    world.record(ARRIVED, at=0)

    assert world.measure(service, at=10).queue_length == 1
    assert world.measure(service, at=300) == TrafficMeasurement(1, seconds(300), 0.0)


def test_missed_departure_is_corrected_on_the_next_green(world: World) -> None:
    service = world.start_service()
    world.add_green(20, 50)
    world.record(ARRIVED, at=0)
    world.record(ARRIVED, at=1)
    world.record(DEPARTED, at=21)

    assert world.measure(service, at=25).queue_length == 1
    assert world.measure(service, at=30).queue_length == 0
    assert world.measure(service, at=400).queue_length == 0
    assert not world.alerts.active


def test_late_event_corrects_the_queue(world: World) -> None:
    service = world.start_service()
    world.record(ARRIVED, at=0)
    assert world.measure(service, at=50).queue_length == 1

    world.record(DEPARTED, at=1)

    assert world.measure(service, at=60).queue_length == 0


def test_old_events_are_not_read_again(world: World) -> None:
    service = world.start_service()
    world.measure(service, at=0)
    world.measure(service, at=1000)
    world.events.oldest_start_requested = None

    world.measure(service, at=1001)

    assert world.events.oldest_start_requested == START + seconds(1001) - POLICY.flow_window


def test_restarted_service_reaches_the_same_result(world: World) -> None:
    service = world.start_service()
    world.record(ARRIVED, at=0)
    world.record(ARRIVED, at=1)
    world.record(DEPARTED, at=200)
    world.measure(service, at=100)

    assert world.measure(service, at=300) == world.measure(world.start_service(), at=300)


def test_clock_set_back_does_not_break_the_analysis(world: World) -> None:
    service = world.start_service()
    world.record(ARRIVED, at=900)
    world.measure(service, at=1000)

    assert world.measure(service, at=0) == TrafficMeasurement(1, seconds(0), 0.0)
    assert world.measure(service, at=1000).queue_length == 1


def test_blocked_movement_raises_an_alert_that_survives_a_restart(world: World) -> None:
    world.record(ARRIVED, at=0)
    world.measure(world.start_service(), at=299)
    assert not world.alerts.active

    world.measure(world.start_service(), at=300)
    world.measure(world.start_service(), at=301)

    (alert,) = world.alerts.active
    assert (alert.kind, alert.movement_id) == (AlertKind.POSSIBLE_INCIDENT, NORTH)
    assert alert.started_at == START
    assert alert.detected_at == START + seconds(300)


def test_alert_stays_open_after_the_vehicles_are_no_longer_counted(world: World) -> None:
    service = world.start_service()
    world.record(ARRIVED, at=0)
    world.measure(service, at=300)

    assert world.measure(service, at=1000).queue_length == 0
    assert len(world.alerts.active) == 1


def test_alert_is_resolved_when_traffic_moves_again(world: World) -> None:
    service = world.start_service()
    world.record(ARRIVED, at=0)
    world.measure(service, at=300)
    world.record(DEPARTED, at=310)

    world.measure(service, at=311)

    assert not world.alerts.active
    assert [resolved_at for _, resolved_at in world.alerts.resolved] == [START + seconds(311)]


observations = st.lists(
    st.tuples(st.integers(0, 1800), st.sampled_from([ARRIVED, DEPARTED]), st.integers(0, 60)),
    max_size=60,
)


@settings(deadline=None, max_examples=100)
@given(observations=observations, step=st.integers(10, 200))
def test_checkpoints_never_change_the_result(
    observations: list[tuple[int, SensorEventType, int]], step: int
) -> None:
    """Regular analysis with late deliveries must equal one analysis of all events."""
    world = World()
    for start in range(0, 1900, 60):
        world.add_green(start, start + 30)
    service = world.start_service()
    pending = sorted(observations, key=lambda item: (item[0] + item[2], item[0]))
    for now in range(0, 1900, step):
        while pending and pending[0][0] + pending[0][2] <= now:
            occurred_at, event_type, _ = pending.pop(0)
            world.record(event_type, at=occurred_at)
        incremental = world.measure(service, at=now)

        assert incremental == world.measure(world.start_service(), at=now)


@pytest.mark.parametrize(
    "build",
    [
        lambda: AnalysisPolicy(flow_window=seconds(0)),
        lambda: AnalysisPolicy(settling_time=seconds(0)),
        lambda: AnalysisPolicy(queue_rules=QueueRules(seconds(1)), startup_history=seconds(69)),
        lambda: AnalysisPolicy(queue_rules=QueueRules(seconds(100)), startup_history=seconds(99)),
    ],
)
def test_impossible_windows_are_rejected(build: Callable[[], AnalysisPolicy]) -> None:
    with pytest.raises(ValueError, match=r"must"):
        build()
