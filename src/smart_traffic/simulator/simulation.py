"""Simulated junctions that react to their signals and report sensor events."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from random import Random
from typing import Final

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.domain.validation import require_between, require_duration
from smart_traffic.simulator.demand import Arrivals
from smart_traffic.simulator.lane import Lane

STEP: Final = timedelta(seconds=1)
PACE: Final = (0.9, 1.1)
"""Slowest and fastest drivers, relative to the usual travel time."""


@dataclass(frozen=True, slots=True)
class SimulatedJunction:
    """A junction with the traffic that wants to pass through it."""

    junction: Junction
    demand: Mapping[MovementId, Arrivals]

    def __post_init__(self) -> None:
        if self.demand.keys() != {movement.movement_id for movement in self.junction.movements}:
            raise InvalidValueError("every movement must have a demand")


@dataclass(frozen=True, slots=True)
class Accident:
    """A period in which no vehicle can leave a movement, even on green."""

    junction_id: JunctionId
    movement_id: MovementId
    starts_after: timedelta
    duration: timedelta

    def __post_init__(self) -> None:
        require_duration("starts_after", self.starts_after)
        require_duration("duration", self.duration)

    def blocks(self, junction_id: JunctionId, movement_id: MovementId, at: timedelta) -> bool:
        """Return whether the movement is blocked at a time since the start."""
        is_here = (junction_id, movement_id) == (self.junction_id, self.movement_id)
        return is_here and self.starts_after <= at < self.starts_after + self.duration


@dataclass(frozen=True, slots=True)
class EmergencyCall:
    """A moment at which a sensor detects an emergency vehicle."""

    junction_id: JunctionId
    movement_id: MovementId
    after: timedelta

    def __post_init__(self) -> None:
        require_duration("after", self.after)


class TrafficSimulation:
    """Advances all junctions together, one second at a time.

    The same seed always produces the same vehicles, whatever the signals do.
    Different ways to control them can therefore be compared on identical traffic.
    """

    def __init__(  # noqa: PLR0913
        self,
        junctions: Sequence[SimulatedJunction],
        started_at: datetime,
        seed: int,
        *,
        links: Sequence[RoadLink] = (),
        accidents: Sequence[Accident] = (),
        emergencies: Sequence[EmergencyCall] = (),
        missed_events: float = 0,
        run_id: str = "sim",
    ) -> None:
        require_between("missed_events", missed_events, 0, 1)
        self._missed_events = missed_events
        self._run_id = run_id
        self._sensor_random = Random(f"{seed}/sensors")
        self._started_at = started_at
        self._elapsed = timedelta(0)
        self._accidents = tuple(accidents)
        self._emergencies = tuple(emergencies)
        self.lanes = {
            (simulated.junction.junction_id, movement.movement_id): Lane(
                movement,
                simulated.demand[movement.movement_id],
                Random(f"{seed}/{simulated.junction.junction_id}/{movement.movement_id}"),
            )
            for simulated in junctions
            for movement in simulated.junction.movements
        }
        self._links = {(link.from_junction, link.from_movement): link for link in links}
        self._road_random = {
            place: Random(f"{seed}/road/{'/'.join(place)}") for place in self._links
        }
        places = {(item.junction_id, item.movement_id) for item in self._accidents}
        places |= {(item.junction_id, item.movement_id) for item in self._emergencies}
        places |= self._links.keys()
        places |= {(link.to_junction, link.to_movement) for link in links}
        if unknown := places - self.lanes.keys():
            raise InvalidValueError(f"unknown places: {sorted(unknown)}")
        self._event_count = 0
        self._unreported: list[SensorEvent] = []

    @property
    def now(self) -> datetime:
        """The simulated time."""
        return self._started_at + self._elapsed

    def step(self, greens: Mapping[JunctionId, frozenset[MovementId]]) -> list[SensorEvent]:
        """Advance one second and return the sensor events, oldest first.

        Args:
            greens: The movements of each junction that may drive in this second.
        """
        start, end = self._elapsed, self._elapsed + STEP
        events, self._unreported = self._unreported, []
        events += [
            self._event(
                call.junction_id,
                call.movement_id,
                SensorEventType.EMERGENCY_VEHICLE_DETECTED,
                call.after,
            )
            for call in self._emergencies
            if start <= call.after < end
        ]
        for (junction_id, movement_id), lane in self.lanes.items():
            can_leave = movement_id in greens[junction_id] and not any(
                accident.blocks(junction_id, movement_id, start) for accident in self._accidents
            )
            for moment, event_type in lane.advance(start, end, can_leave=can_leave):
                events.append(self._event(junction_id, movement_id, event_type, moment))
                if event_type is SensorEventType.VEHICLE_DEPARTED:
                    self._send_on((junction_id, movement_id), moment)
        self._elapsed = end
        reported = [event for event in events if not self._is_missed()]
        return sorted(reported, key=lambda event: event.occurred_at)

    def _is_missed(self) -> bool:
        return self._missed_events > 0 and self._sensor_random.random() < self._missed_events

    def change_queue(self, junction_id: JunctionId, movement_id: MovementId, change: int) -> int:
        """Add waiting vehicles, or remove them if ``change`` is negative.

        The sensors report the change in the next step.

        Returns:
            The change that was possible, given the vehicles and the room in the lane.

        Raises:
            KeyError: There is no such lane.
        """
        lane = self.lanes[junction_id, movement_id]
        if change >= 0:
            changed = lane.add_waiting(change, self._elapsed)
            event_type = SensorEventType.VEHICLE_ARRIVED
        else:
            changed = -lane.remove_waiting(-change)
            event_type = SensorEventType.VEHICLE_DEPARTED
        self._unreported += [
            self._event(junction_id, movement_id, event_type, self._elapsed)
            for _ in range(abs(changed))
        ]
        return changed

    def possible_change(self, junction_id: JunctionId, movement_id: MovementId, change: int) -> int:
        """Return what ``change_queue`` would change, without doing it."""
        return self.lanes[junction_id, movement_id].possible_change(change)

    def restore_queue(self, junction_id: JunctionId, movement_id: MovementId, count: int) -> None:
        """Fill a lane with vehicles that the sensors already reported before."""
        self.lanes[junction_id, movement_id].add_waiting(count, self._elapsed)

    def _send_on(self, place: tuple[JunctionId, MovementId], moment: timedelta) -> None:
        """Let a vehicle drive to the next junction, unless it turns off before."""
        link = self._links.get(place)
        if link is None:
            return
        random = self._road_random[place]
        continues, pace = random.random() < link.share, random.uniform(*PACE)
        if continues:
            arrival = moment + max(link.travel_time * pace, STEP)
            self.lanes[link.to_junction, link.to_movement].expect(arrival)

    def _event(
        self,
        junction_id: JunctionId,
        movement_id: MovementId,
        event_type: SensorEventType,
        moment: timedelta,
    ) -> SensorEvent:
        self._event_count += 1
        return SensorEvent(
            event_id=EventId(f"{self._run_id}-{self._event_count}"),
            junction_id=junction_id,
            movement_id=movement_id,
            event_type=event_type,
            occurred_at=self._started_at + moment,
        )
