from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import count, pairwise

import pytest
from tests.fakes import (
    FakeClock,
    InMemoryAlerts,
    InMemoryCongestion,
    InMemoryEvents,
    InMemoryGreens,
    InMemoryJunctions,
    InMemoryRoads,
)

from smart_traffic.application.control import ControlPolicy, FixedTiming, SignalControlService
from smart_traffic.application.forecast import ArrivalForecast
from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.congestion import TrafficMeasurement
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import SignalMode
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
NORTH, SOUTH = MovementId("north_straight_or_right"), MovementId("south_straight_or_right")
NORTH_LEFT = MovementId("north_left")
EAST, WEST_LEFT = MovementId("east_straight_or_right"), MovementId("west_left")
NS, NS_LEFT = "north_south_straight_or_right", "north_south_left"
EW, EW_LEFT = "east_west_straight_or_right", "east_west_left"
ALL_PHASES = [NS_LEFT, NS, EW_LEFT, EW]
ADAPTIVE, FIXED = SignalMode.ADAPTIVE, SignalMode.FIXED
EMERGENCY, GREEN_WAVE = SignalMode.EMERGENCY, SignalMode.GREEN_WAVE


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)


@dataclass
class World:
    """A junction whose measurements and events are written by the test."""

    junction: Junction
    policy: ControlPolicy = field(default_factory=ControlPolicy)
    clock: FakeClock = field(default_factory=lambda: FakeClock(START))
    events: InMemoryEvents = field(default_factory=InMemoryEvents)
    congestion: InMemoryCongestion = field(default_factory=InMemoryCongestion)
    alerts: InMemoryAlerts = field(default_factory=InMemoryAlerts)
    greens: InMemoryGreens = field(default_factory=InMemoryGreens)
    queues: dict[MovementId, int] = field(default_factory=dict)
    roads: InMemoryRoads = field(default_factory=InMemoryRoads)
    ids: "count[int]" = field(default_factory=count)

    def start(self) -> SignalControlService:
        return SignalControlService(
            InMemoryJunctions(self.junction),
            self.events,
            self.congestion,
            self.alerts,
            self.greens,
            forecast=ArrivalForecast(self.roads, self.events),
            clock=self.clock,
            policy=self.policy,
        )

    def report(self, event_type: SensorEventType, movement_id: MovementId, age: float = 1) -> None:
        event_id = EventId(f"e{next(self.ids)}")
        occurred_at = self.clock.current - seconds(age)
        junction_id = self.junction.junction_id
        self.events.add(SensorEvent(event_id, junction_id, movement_id, event_type, occurred_at))

    def measure(self) -> None:
        measurements = {
            movement.movement_id: TrafficMeasurement(
                self.queues.get(movement.movement_id, 0), timedelta(0), 0.0
            )
            for movement in self.junction.movements
        }
        now = self.clock.current
        self.congestion.add(CongestionModel().assess(self.junction, measurements, now))

    def run(self, control: SignalControlService, duration: int, *, sensors: bool = True) -> None:
        """Advance second by second, with working sensors unless told otherwise."""
        for _ in range(duration):
            if sensors:
                self.report(SensorEventType.VEHICLE_ARRIVED, NORTH)
                self.measure()
            control.tick()
            self.clock.current += seconds(1)

    @property
    def history(self) -> list[tuple[str, float, SignalMode]]:
        """Phase, length of the green and reason, in order."""
        return [
            (item.phase_id, (item.ends_at - item.started_at).total_seconds(), item.mode)
            for item in self.greens.stored.values()
        ]

    @property
    def phases(self) -> list[str]:
        return [phase_id for phase_id, _, _ in self.history]


@pytest.fixture
def world(make_junction: Callable[..., Junction]) -> World:
    phases = {phase.phase_id: phase for phase in make_junction().phases}
    return World(make_junction(phases=[phases[name] for name in ALL_PHASES]))  # type: ignore[index]


def warmed_up(world: World) -> SignalControlService:
    """Start the control and let every phase have its first green light."""
    control = world.start()
    world.run(control, 60)
    world.greens.stored.clear()
    return control


def test_first_cycle_serves_every_phase(world: World) -> None:
    world.queues = {NORTH: 10}
    world.run(world.start(), 70)

    assert world.history == [
        (NS_LEFT, 10, ADAPTIVE),
        (NS, 20, ADAPTIVE),
        (EW_LEFT, 10, ADAPTIVE),
        (EW, 10, ADAPTIVE),
    ]


def test_busy_road_gets_more_green_and_empty_phases_are_skipped(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20, EAST: 5}
    world.run(control, 65)

    assert world.history == [(NS, 40, ADAPTIVE), (EW, 10, ADAPTIVE), (NS, 40, ADAPTIVE)]


def test_longest_queue_of_a_phase_decides(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 6, SOUTH: 15}
    world.run(control, 10)

    assert world.history == [(NS, 30, ADAPTIVE)]


def test_empty_junction_rotates_quickly(world: World) -> None:
    control = warmed_up(world)
    world.run(control, 60)

    assert world.history == [(phase, 10, ADAPTIVE) for phase in ALL_PHASES]


def test_single_waiting_vehicle_is_never_starved_by_full_roads(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20, SOUTH: 20, EAST: 20}
    world.run(control, 30)
    world.queues[WEST_LEFT] = 1
    waiting_since = world.clock.current
    world.run(control, 240)

    served = [item for item in world.greens.stored.values() if item.phase_id == EW_LEFT]
    assert served[0].started_at - waiting_since <= 2 * world.junction.timing.cycle


def test_phase_whose_sensor_is_dead_still_gets_green(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20}
    world.run(control, 600)

    starts = [item.started_at for item in world.greens.stored.values() if item.phase_id == EW_LEFT]
    limit = world.policy.longest_skip + world.junction.timing.cycle
    assert len(starts) >= 2
    assert all(later - earlier <= limit for earlier, later in pairwise(starts))


def test_blocked_road_gets_only_the_minimum(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20, EAST: 10}
    place = (world.junction.junction_id, NORTH)
    world.alerts.open(Alert(*place, AlertKind.POSSIBLE_INCIDENT, START, START))
    world.run(control, 30)

    assert world.history == [(NS, 10, ADAPTIVE), (EW, 20, ADAPTIVE)]


def test_long_wait_alert_does_not_take_green_away(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 15}
    world.alerts.open(Alert(world.junction.junction_id, NORTH, AlertKind.LONG_WAIT, START, START))
    world.run(control, 5)

    assert world.history == [(NS, 30, ADAPTIVE)]


def test_pedestrian_gets_a_phase_that_would_be_skipped_once(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 5}
    world.report(SensorEventType.PEDESTRIAN_REQUESTED, WEST_LEFT)
    world.run(control, 60)

    assert world.phases == [NS, EW_LEFT, NS, NS]


def test_emergency_vehicle_goes_next_after_a_safe_transition(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20, EAST: 20, WEST_LEFT: 7}
    world.run(control, 15)
    world.report(SensorEventType.EMERGENCY_VEHICLE_DETECTED, WEST_LEFT, age=0.5)
    world.run(control, 60)

    first, second, third = list(world.greens.stored.values())[:3]
    assert (first.phase_id, first.ends_at - first.started_at) == (NS, seconds(15))
    assert (second.phase_id, second.mode) == (EW_LEFT, EMERGENCY)
    assert second.started_at - first.ends_at == world.junction.timing.clearance
    assert second.ends_at - second.started_at == seconds(16)
    assert third.phase_id == EW


def test_emergency_vehicle_keeps_a_light_that_is_already_green(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 5}
    world.run(control, 8)
    world.queues = {NORTH: 9}
    world.report(SensorEventType.EMERGENCY_VEHICLE_DETECTED, NORTH)
    world.run(control, 1)

    assert world.history == [(NS, 28, EMERGENCY)]


def test_two_emergencies_are_served_in_order_of_detection(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20}
    world.run(control, 11)
    world.report(SensorEventType.EMERGENCY_VEHICLE_DETECTED, WEST_LEFT, age=2)
    world.report(SensorEventType.EMERGENCY_VEHICLE_DETECTED, EAST, age=1)
    world.run(control, 50)

    assert world.phases[:3] == [NS, EW_LEFT, EW]


def test_sensor_that_keeps_reporting_emergencies_does_not_stop_the_others(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20, EAST: 20, WEST_LEFT: 1}
    for _ in range(400):
        world.report(SensorEventType.EMERGENCY_VEHICLE_DETECTED, WEST_LEFT, age=0.5)
        world.run(control, 1)

    assert world.phases.count(NS) >= 3
    assert world.phases.count(EW) >= 3


def test_emergency_before_any_measurement_gets_the_longest_green(world: World) -> None:
    control = world.start()
    world.run(control, 3, sensors=False)
    world.report(SensorEventType.EMERGENCY_VEHICLE_DETECTED, WEST_LEFT)
    world.run(control, 30, sensors=False)

    assert world.history[1] == (EW_LEFT, 60, EMERGENCY)


def test_silent_sensors_lead_to_fixed_times_and_back(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 5}
    for _ in range(420):
        world.measure()
        world.run(control, 1, sensors=False)
    assert world.history[0][2] is ADAPTIVE
    assert world.history[-1][1:] == (25, FIXED)

    world.run(control, 130)
    assert world.history[-1][2] is ADAPTIVE


def test_old_measurements_lead_to_fixed_times(world: World) -> None:
    control = warmed_up(world)
    for _ in range(100):
        world.report(SensorEventType.VEHICLE_ARRIVED, NORTH)
        world.run(control, 1, sensors=False)

    assert world.history[-1][2] is FIXED


def test_adaptive_control_can_be_turned_off(world: World) -> None:
    world.policy = ControlPolicy(is_adaptive=False)
    world.queues = {NORTH: 20}
    control = world.start()
    world.run(control, 10)
    world.report(SensorEventType.EMERGENCY_VEHICLE_DETECTED, WEST_LEFT)
    world.run(control, 110)

    assert world.history == [(phase, 25, FIXED) for phase in ALL_PHASES]


def test_restarted_control_continues_the_current_light(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20}
    world.run(control, 5)
    before = world.history

    assert NORTH in world.start().tick()[world.junction.junction_id]
    assert world.history == before


def test_control_recovers_when_the_clock_is_set_back(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 5}
    world.run(control, 3)
    world.clock.current -= timedelta(hours=1)
    world.run(control, 60)

    assert len(world.history) >= 4


@pytest.mark.parametrize(
    "build",
    [
        lambda zero: ControlPolicy(time_per_vehicle=zero),
        lambda zero: ControlPolicy(longest_skip=zero),
        lambda zero: ControlPolicy(silence_limit=zero),
        lambda zero: ControlPolicy(measurement_limit=zero),
        lambda zero: ControlPolicy(emergency_memory=zero),
        lambda zero: ControlPolicy(platoon_gap=zero),
    ],
)
def test_impossible_limits_are_rejected(build: Callable[[timedelta], ControlPolicy]) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        build(timedelta(0))


UPSTREAM = JunctionId("upstream")
TRAVEL = seconds(30)


@pytest.fixture
def connected(world: World) -> World:
    """The same junction, with a road from another one that leads to its north."""
    world.roads.add(RoadLink(UPSTREAM, NORTH, world.junction.junction_id, NORTH, TRAVEL, 1.0))
    return world


def send_platoon(world: World, *seconds_until_arrival: float) -> None:
    """Let vehicles pass the other junction, so that they arrive at the given times."""
    for time in seconds_until_arrival:
        event_id = EventId(f"p{next(world.ids)}")
        passed_at = world.clock.current + seconds(time) - TRAVEL
        world.events.add(
            SensorEvent(event_id, UPSTREAM, NORTH, SensorEventType.VEHICLE_DEPARTED, passed_at)
        )


def test_platoon_keeps_the_green_light_until_it_has_passed(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {NORTH: 5, EAST: 5}
    connected.run(control, 1)
    send_platoon(connected, 11, 13, 15)
    connected.run(control, 20)

    assert connected.history == [(NS, 18, GREEN_WAVE)]


def test_gap_after_a_platoon_ends_the_green_light(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {NORTH: 5, EAST: 5}
    connected.run(control, 1)
    send_platoon(connected, 11, 25)
    connected.run(control, 14)

    assert connected.history == [(NS, 14, GREEN_WAVE)]


def test_endless_platoon_cannot_take_the_time_of_the_others(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {NORTH: 5, EAST: 20, WEST_LEFT: 1}
    for _ in range(240):
        send_platoon(connected, 1)
        connected.run(control, 1)

    lights = list(connected.greens.stored.values())
    for phase in (EW, EW_LEFT):
        starts = [START + seconds(60)]
        starts += [light.started_at for light in lights if light.phase_id == phase]
        assert max(b - a for a, b in pairwise(starts)) <= 2 * connected.junction.timing.cycle
    assert max(length for _, length, _ in connected.history) <= 60


def test_road_with_an_approaching_platoon_is_not_skipped(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {EAST: 5}
    send_platoon(connected, 20, 22, 24)
    connected.run(control, 40)

    assert connected.phases[:2] == [EW, NS]


def test_phase_is_brought_forward_to_meet_a_platoon(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {NORTH_LEFT: 5}
    send_platoon(connected, 8, 10, 12)
    connected.run(control, 40)

    assert connected.phases[:2] == [NS, NS_LEFT]
    assert connected.history[0][2] is GREEN_WAVE


def test_single_vehicle_does_not_change_the_order(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {NORTH_LEFT: 5}
    send_platoon(connected, 8)
    connected.run(control, 40)

    assert connected.phases[:2] == [NS_LEFT, NS]


def test_green_wave_can_be_turned_off_while_running(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {NORTH: 5, EAST: 5}
    control.policy = ControlPolicy(has_green_wave=False)
    connected.run(control, 1)
    send_platoon(connected, 11, 13, 15)
    connected.run(control, 14)

    assert connected.history == [(NS, 10, ADAPTIVE)]


def test_smart_lights_can_be_turned_off_and_on_while_running(world: World) -> None:
    control = warmed_up(world)
    world.queues = {NORTH: 20}
    control.policy = ControlPolicy(is_adaptive=False)
    world.run(control, 130)
    assert {mode for _, _, mode in world.history} == {FIXED}

    control.policy = ControlPolicy()
    world.run(control, 130)
    assert world.history[-1][2] is ADAPTIVE


def test_green_wave_never_makes_a_full_cycle_longer(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {NORTH_LEFT: 20, NORTH: 5, WEST_LEFT: 20, EAST: 20}
    for _ in range(500):
        send_platoon(connected, 1, 2, 3)
        connected.run(control, 1)

    lights = connected.greens.stored.values()
    starts = [light.started_at for light in lights if light.phase_id == EW]
    # The control acts once a second, so each of the four phases may start a bit late.
    longest = connected.junction.timing.cycle + seconds(4)
    assert len(starts) >= 4
    assert all(later - earlier <= longest for earlier, later in pairwise(starts))


def test_fixed_lights_are_not_changed_for_a_platoon(connected: World) -> None:
    send_platoon(connected, 55, 57, 59)
    connected.run(connected.start(), 90, sensors=False)

    assert connected.history[:2] == [(NS_LEFT, 25, FIXED), (NS, 25, FIXED)]


def test_light_for_an_emergency_vehicle_is_not_turned_into_a_green_wave(connected: World) -> None:
    control = warmed_up(connected)
    connected.queues = {NORTH: 5}
    connected.report(SensorEventType.EMERGENCY_VEHICLE_DETECTED, NORTH)
    send_platoon(connected, 13, 15, 17)
    connected.run(control, 30)

    assert connected.history[0] == (NS, 12, EMERGENCY)


def test_planned_times_are_used_and_start_after_their_offset(world: World) -> None:
    greens = tuple(map(seconds, (12, 50, 14, 24)))
    timings = {world.junction.junction_id: FixedTiming(greens, seconds(30))}
    world.policy = ControlPolicy(is_adaptive=False, fixed_timings=timings)
    world.run(world.start(), 150)

    lights = list(world.greens.stored.values())
    assert lights[0].started_at == START + seconds(30)
    assert world.history[:4] == [
        (NS_LEFT, 12, FIXED),
        (NS, 50, FIXED),
        (EW_LEFT, 14, FIXED),
        (EW, 24, FIXED),
    ]


@pytest.mark.parametrize("greens", [(30, 30, 30), (5, 50, 14, 24), (60, 60, 60, 60)])
def test_planned_times_that_do_not_fit_are_refused(world: World, greens: tuple[int, ...]) -> None:
    timing = FixedTiming(tuple(map(seconds, greens)))

    with pytest.raises((ValueError, InvalidValueError)):
        timing.plan_for(world.junction)
