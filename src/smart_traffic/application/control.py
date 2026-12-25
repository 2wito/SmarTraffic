"""Use case: decide which phase gets a green light, and for how long."""

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from smart_traffic.application.forecast import ArrivalForecast, Platoon
from smart_traffic.application.ports import (
    AlertRepository,
    Clock,
    CongestionRepository,
    GreenPeriodRepository,
    JunctionRepository,
    SensorEventRepository,
)
from smart_traffic.domain.alert import AlertKind
from smart_traffic.domain.congestion import JunctionCongestion, MovementCongestion
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import GreenPeriod, JunctionSignal, SignalMode
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.domain.signal import Phase
from smart_traffic.domain.signal_plan import PhaseDemand, SignalPlan, demand_plan, fixed_plan

logger = logging.getLogger(__name__)

ONE_MINUTE = timedelta(minutes=1)
WAVE_MODES = frozenset({SignalMode.ADAPTIVE, SignalMode.GREEN_WAVE})
MIN_PLATOON = 3


@dataclass(frozen=True, slots=True)
class FixedTiming:
    """Fixed times that an engineer planned for one junction.

    Attributes:
        greens: Green time of each phase, in the order of the junction.
        offset: Delay of the first cycle. Different offsets let vehicles that drive
            at the usual speed find the next light green.
    """

    greens: tuple[timedelta, ...]
    offset: timedelta = timedelta(0)

    def plan_for(self, junction: Junction) -> SignalPlan:
        """Return the plan, or raise an error if it does not fit the junction."""
        phase_ids = [phase.phase_id for phase in junction.phases]
        return SignalPlan(junction, dict(zip(phase_ids, self.greens, strict=True)))


@dataclass(frozen=True, slots=True)
class ControlPolicy:
    """Limits of the adaptive control.

    Attributes:
        is_adaptive: When false, the lights always use fixed times.
        fixed_timings: Planned times to use whenever the lights are fixed. Other
            junctions share their cycle equally between the phases.
        time_per_vehicle: Green time that one waiting vehicle needs.
        longest_skip: A phase without detected vehicles still gets a green light
            this often, because its sensor may be broken.
        silence_limit: Without any event for this long, the sensors of the junction
            are not trusted and fixed times are used.
        measurement_limit: Older measurements are not used either.
        emergency_memory: How long an emergency vehicle is expected to need help.
        has_green_wave: Whether the lights also adapt to vehicles that are still on
            their way from the previous junction.
        platoon_gap: Largest gap between vehicles that still belong together.
    """

    is_adaptive: bool = True
    fixed_timings: Mapping[JunctionId, FixedTiming] = field(default_factory=dict)
    time_per_vehicle: timedelta = timedelta(seconds=2)
    longest_skip: timedelta = timedelta(minutes=3)
    silence_limit: timedelta = timedelta(minutes=5)
    measurement_limit: timedelta = timedelta(seconds=30)
    emergency_memory: timedelta = timedelta(seconds=60)
    has_green_wave: bool = True
    platoon_gap: timedelta = timedelta(seconds=5)

    def __post_init__(self) -> None:
        durations = (
            self.time_per_vehicle,
            self.longest_skip,
            self.silence_limit,
            self.measurement_limit,
            self.emergency_memory,
            self.platoon_gap,
        )
        if min(durations) <= timedelta(0):
            raise ValueError("control limits must be positive")


@dataclass(frozen=True, slots=True)
class _PlannedGreen:
    phase_id: PhaseId
    duration: timedelta
    mode: SignalMode


@dataclass(slots=True)
class _Controller:
    """What the control remembers about one junction."""

    signal: JunctionSignal
    starts_at: datetime | None = None
    upcoming: list[_PlannedGreen] = field(default_factory=list)
    cycle_ends_by: datetime | None = None
    last_green_at: dict[PhaseId, datetime] = field(default_factory=dict)
    handled_emergencies: dict[EventId, datetime] = field(default_factory=dict)
    helped_this_cycle: set[PhaseId] = field(default_factory=set)


class SignalControlService:
    """Runs the traffic lights of all junctions.

    A new plan is made at the start of every cycle. Everybody who waits then gets
    at least the minimum green within that cycle, so everybody gets a green light
    within two cycles, however busy the others are. Only an emergency can add to it.

    The policy may be replaced at any time and applies from the next cycle on. An
    instance is not thread-safe.
    """

    def __init__(  # noqa: PLR0913
        self,
        junctions: JunctionRepository,
        events: SensorEventRepository,
        congestion: CongestionRepository,
        alerts: AlertRepository,
        greens: GreenPeriodRepository,
        *,
        forecast: ArrivalForecast,
        clock: Clock,
        policy: ControlPolicy,
    ) -> None:
        self._events = events
        self._congestion = congestion
        self._alerts = alerts
        self._greens = greens
        self._forecast = forecast
        self._clock = clock
        self.policy = policy
        self._controllers = {
            junction.junction_id: _Controller(
                JunctionSignal(junction, greens.get_latest(junction.junction_id))
            )
            for junction in junctions.list_all()
        }

    def tick(self) -> dict[JunctionId, frozenset[MovementId]]:
        """Bring all lights up to date and return who may drive. Call every second."""
        now = self._clock.now()
        return {
            junction_id: self._advance(controller, now)
            for junction_id, controller in self._controllers.items()
        }

    def _advance(self, controller: _Controller, now: datetime) -> frozenset[MovementId]:
        signal = controller.signal
        before = signal.current
        signal.follow_clock_set_back(now)
        if signal.current is None and now < self._first_start(controller, now):
            return frozenset()
        platoons = self._platoons(controller, now)
        if self.policy.is_adaptive:
            self._help_emergency_vehicles(controller, now)
            self._wait_for_platoon(controller, platoons, now)
        if signal.is_clear(now):
            if not controller.upcoming:
                self._start_cycle(controller, platoons, now)
            following = self._take_next(controller, platoons, now)
            signal.start_green(following.phase_id, following.duration, following.mode, now)
            controller.last_green_at[following.phase_id] = now
        if signal.current is not None and signal.current != before:
            self._greens.save(signal.current)
        return signal.green_movements(now)

    def _first_start(self, controller: _Controller, now: datetime) -> datetime:
        if controller.starts_at is None:
            timing = self.policy.fixed_timings.get(controller.signal.junction.junction_id)
            offset = timedelta(0)
            if timing is not None and not self.policy.is_adaptive:
                offset = timing.offset
            controller.starts_at = now + offset
        return controller.starts_at

    def _start_cycle(
        self, controller: _Controller, platoons: Sequence[Platoon], now: datetime
    ) -> None:
        junction = controller.signal.junction
        controller.helped_this_cycle.clear()
        measurement = self._trusted_measurement(junction.junction_id, now)
        if measurement is None:
            timing = self.policy.fixed_timings.get(junction.junction_id)
            plan = timing.plan_for(junction) if timing else fixed_plan(junction)
            mode = SignalMode.FIXED
        else:
            plan, mode = self._plan(controller, measurement, platoons, now), SignalMode.ADAPTIVE
        controller.upcoming = [
            _PlannedGreen(phase_id, green, mode) for phase_id, green in plan.greens
        ]
        controller.cycle_ends_by = now + junction.timing.cycle

    def _platoons(self, controller: _Controller, now: datetime) -> Sequence[Platoon]:
        current = controller.signal.current
        is_green_continuing = (
            current is not None
            and current.started_at <= now < current.ends_at - self.policy.platoon_gap
        )
        if is_green_continuing or not (self.policy.is_adaptive and self.policy.has_green_wave):
            return []
        return self._forecast.platoons(controller.signal.junction.junction_id, now)

    def _wait_for_platoon(
        self, controller: _Controller, platoons: Sequence[Platoon], now: datetime
    ) -> None:
        """Keep a green light that is about to end if more vehicles are about to arrive.

        The cycle never becomes longer than planned, so nobody else is starved.
        """
        signal = controller.signal
        current = signal.current
        going = signal.green_movements(now)
        if current is None or not going or current.mode not in WAVE_MODES:
            return
        gap = self.policy.platoon_gap
        end = current.ends_at
        for platoon in platoons:
            if platoon.link.to_movement in going:
                for arrival in platoon.arrivals:
                    if now <= arrival <= end + gap:
                        end = max(end, arrival + self.policy.time_per_vehicle)
        end = min(end, self._latest_end(controller, current))
        if end > current.ends_at:
            signal.hold_green(end, SignalMode.GREEN_WAVE, now)

    def _latest_end(self, controller: _Controller, current: GreenPeriod) -> datetime:
        timing = controller.signal.junction.timing
        longest = current.started_at + timing.max_green
        if controller.cycle_ends_by is None:
            return longest
        reserved = sum(
            (item.duration + timing.clearance for item in controller.upcoming), timing.clearance
        )
        return min(longest, controller.cycle_ends_by - reserved)

    def _take_next(
        self, controller: _Controller, platoons: Sequence[Platoon], now: datetime
    ) -> _PlannedGreen:
        """Remove and return the green that should come now.

        The order within a cycle may change, so that a platoon meets a green light.
        """
        upcoming = controller.upcoming
        first = upcoming[0]
        if len(upcoming) == 1 or first.mode not in WAVE_MODES:
            return upcoming.pop(0)
        clearance = controller.signal.junction.timing.clearance
        arrivals = [self._platoon_arrival(controller, item, platoons, now) for item in upcoming]

        # Bring a phase forward if its platoon would arrive during the first one.
        first_ends = now + first.duration + clearance
        soonest = min(arrivals[0] or first_ends, first_ends)
        for index, arrival in enumerate(arrivals):
            if index > 0 and arrival is not None and arrival < soonest:
                return replace(upcoming.pop(index), mode=SignalMode.GREEN_WAVE)

        # Let another phase go before the first one if there is time until its platoon.
        second = upcoming[1]
        time_for_second = now + second.duration + clearance
        if arrivals[0] is not None and arrivals[1] is None and arrivals[0] >= time_for_second:
            return upcoming.pop(1)
        return upcoming.pop(0)

    def _platoon_arrival(
        self,
        controller: _Controller,
        item: _PlannedGreen,
        platoons: Sequence[Platoon],
        now: datetime,
    ) -> datetime | None:
        """Return when the first platoon of a phase arrives, if there is one."""
        phase = controller.signal.junction.get_phase(item.phase_id)
        arrivals = [
            [arrival for arrival in platoon.arrivals if arrival >= now]
            for platoon in platoons
            if platoon.link.to_movement in phase.movement_ids
        ]
        return min((times[0] for times in arrivals if len(times) >= MIN_PLATOON), default=None)

    def _queue_length(self, controller: _Controller, movement_id: MovementId) -> int:
        latest = self._congestion.get_latest(controller.signal.junction.junction_id)
        if latest is None:
            return 0
        return next(
            item.measurement.queue_length
            for item in latest.movements
            if item.movement_id == movement_id
        )

    def _trusted_measurement(
        self, junction_id: JunctionId, now: datetime
    ) -> JunctionCongestion | None:
        if not self.policy.is_adaptive:
            return None
        last_event_at = self._events.get_latest_time(junction_id)
        if last_event_at is None or now - last_event_at > self.policy.silence_limit:
            return None
        latest = self._congestion.get_latest(junction_id)
        if latest is None or now - latest.measured_at > self.policy.measurement_limit:
            return None
        return latest

    def _plan(
        self,
        controller: _Controller,
        measurement: JunctionCongestion,
        platoons: Sequence[Platoon],
        now: datetime,
    ) -> SignalPlan:
        junction = controller.signal.junction
        measured = {item.movement_id: item for item in measurement.movements}
        blocked = {
            alert.movement_id
            for alert in self._alerts.list_active(junction.junction_id)
            if alert.kind is AlertKind.POSSIBLE_INCIDENT
        }
        pedestrians = self._waiting_pedestrians(controller, now)
        demand = {
            phase.phase_id: self._demand(
                junction, [measured[item] for item in phase.movement_ids - blocked]
            )
            for phase in junction.phases
            if any(measured[item].measurement.queue_length for item in phase.movement_ids)
            or phase.phase_id in pedestrians
            or any(platoon.link.to_movement in phase.movement_ids for platoon in platoons)
            or self._is_overdue(controller, phase, now)
        }
        if not demand:
            # Short equal greens: whoever arrives next will not wait long.
            demand = {phase.phase_id: self._demand(junction, []) for phase in junction.phases}
        return demand_plan(junction, demand)

    def _demand(self, junction: Junction, movements: Iterable[MovementCongestion]) -> PhaseDemand:
        """Return the demand of a phase. A blocked road is left out by the caller."""
        half_cycle = junction.timing.cycle / 2
        load, vehicles = 0.0, 0.0
        for movement in movements:
            arriving = movement.measurement.flow_per_minute * (half_cycle / ONE_MINUTE)
            load = max(load, movement.load)
            vehicles = max(vehicles, movement.measurement.queue_length + arriving)
        return PhaseDemand(load, vehicles * self.policy.time_per_vehicle)

    def _is_overdue(self, controller: _Controller, phase: Phase, now: datetime) -> bool:
        last = controller.last_green_at.get(phase.phase_id)
        return last is None or now - last >= self.policy.longest_skip

    def _waiting_pedestrians(self, controller: _Controller, now: datetime) -> set[PhaseId]:
        """Return the phases during which a pedestrian asked to cross."""
        start = now - self.policy.longest_skip
        requests = self._recent_events(controller, SensorEventType.PEDESTRIAN_REQUESTED, start, now)
        return {
            phase.phase_id
            for phase in controller.signal.junction.phases
            for request in requests
            if request.movement_id in phase.movement_ids
            and request.occurred_at >= controller.last_green_at.get(phase.phase_id, start)
        }

    def _help_emergency_vehicles(self, controller: _Controller, now: datetime) -> None:
        start = now - self.policy.emergency_memory
        controller.handled_emergencies = {
            event_id: at for event_id, at in controller.handled_emergencies.items() if at >= start
        }
        calls = self._recent_events(
            controller, SensorEventType.EMERGENCY_VEHICLE_DETECTED, start, now
        )
        for call in calls:
            if call.event_id not in controller.handled_emergencies:
                controller.handled_emergencies[call.event_id] = call.occurred_at
                self._help(controller, call, now)

    def _help(self, controller: _Controller, call: SensorEvent, now: datetime) -> None:
        """Let an emergency vehicle go next, after the usual safe transition.

        Each phase can be helped once per cycle. A sensor that keeps reporting an
        emergency can therefore not stop everybody else.
        """
        signal = controller.signal
        junction = signal.junction
        phase = next(item for item in junction.phases if call.movement_id in item.movement_ids)
        if phase.phase_id in controller.helped_this_cycle:
            return
        controller.helped_this_cycle.add(phase.phase_id)
        logger.warning("emergency vehicle at %s/%s", junction.junction_id, call.movement_id)
        green = self._green_to_clear(controller, call.movement_id)
        if call.movement_id in signal.green_movements(now):
            signal.hold_green(now + green, SignalMode.EMERGENCY, now)
            return
        signal.shorten_green(now)
        waiting = [item for item in controller.upcoming if item.phase_id != phase.phase_id]
        emergencies = [item for item in waiting if item.mode is SignalMode.EMERGENCY]
        others = [item for item in waiting if item.mode is not SignalMode.EMERGENCY]
        emergencies.append(_PlannedGreen(phase.phase_id, green, SignalMode.EMERGENCY))
        controller.upcoming = emergencies + others

    def _green_to_clear(self, controller: _Controller, movement_id: MovementId) -> timedelta:
        """Return the green needed for all vehicles ahead of the emergency vehicle."""
        timing = controller.signal.junction.timing
        if self._congestion.get_latest(controller.signal.junction.junction_id) is None:
            return timing.max_green
        queue = self._queue_length(controller, movement_id)
        needed = (queue + 1) * self.policy.time_per_vehicle
        return min(max(needed, timing.min_green), timing.max_green)

    def _recent_events(
        self,
        controller: _Controller,
        event_type: SensorEventType,
        start: datetime,
        now: datetime,
    ) -> Sequence[SensorEvent]:
        junction_id = controller.signal.junction.junction_id
        return self._events.list_between(junction_id, start, now, only=event_type)
