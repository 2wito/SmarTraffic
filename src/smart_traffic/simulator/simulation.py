"""Simulated junctions that react to their signals and report sensor events."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from random import Random
from typing import Final

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.sensor_event import SensorEvent
from smart_traffic.domain.signal_plan import SignalPlan
from smart_traffic.domain.validation import require_duration
from smart_traffic.simulator.demand import Demand
from smart_traffic.simulator.lane import Lane

STEP: Final = timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class SimulatedJunction:
    """A junction with the traffic that wants to pass through it."""

    junction: Junction
    demand: Mapping[MovementId, Demand]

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


class TrafficSimulation:
    """Advances all junctions together, one second at a time.

    The same seed always produces the same vehicles, whatever the signals do.
    Different signal plans can therefore be compared on identical traffic.
    """

    def __init__(
        self,
        junctions: Sequence[SimulatedJunction],
        started_at: datetime,
        seed: int,
        accidents: Sequence[Accident] = (),
    ) -> None:
        self._started_at = started_at
        self._elapsed = timedelta(0)
        self._accidents = tuple(accidents)
        self._plans = {
            simulated.junction.junction_id: SignalPlan.with_equal_greens(simulated.junction)
            for simulated in junctions
        }
        self.lanes = {
            (simulated.junction.junction_id, movement.movement_id): Lane(
                movement,
                simulated.demand[movement.movement_id],
                Random(f"{seed}/{simulated.junction.junction_id}/{movement.movement_id}"),
            )
            for simulated in junctions
            for movement in simulated.junction.movements
        }
        for accident in self._accidents:
            if (accident.junction_id, accident.movement_id) not in self.lanes:
                raise InvalidValueError(f"accident in an unknown place: {accident}")
        self._event_count = 0

    @property
    def now(self) -> datetime:
        """The simulated time."""
        return self._started_at + self._elapsed

    def step(self) -> list[SensorEvent]:
        """Advance one second and return the sensor events, oldest first."""
        start, end = self._elapsed, self._elapsed + STEP
        greens = {
            junction_id: plan.green_movements(start) for junction_id, plan in self._plans.items()
        }
        events: list[SensorEvent] = []
        for (junction_id, movement_id), lane in self.lanes.items():
            can_leave = movement_id in greens[junction_id] and not any(
                accident.blocks(junction_id, movement_id, start) for accident in self._accidents
            )
            for moment, event_type in lane.advance(start, end, can_leave=can_leave):
                self._event_count += 1
                events.append(
                    SensorEvent(
                        event_id=EventId(f"sim-{self._event_count}"),
                        junction_id=junction_id,
                        movement_id=movement_id,
                        event_type=event_type,
                        occurred_at=self._started_at + moment,
                    )
                )
        self._elapsed = end
        return sorted(events, key=lambda event: event.occurred_at)
