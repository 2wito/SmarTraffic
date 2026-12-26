"""The example city: three four-way junctions along one main road."""

from argparse import Namespace
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Protocol, Self

from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.domain.signal import Phase, SignalTiming
from smart_traffic.simulator.demand import Demand
from smart_traffic.simulator.simulation import (
    Accident,
    EmergencyCall,
    SimulatedJunction,
    TrafficSimulation,
)

TIMING: Final = SignalTiming.from_seconds(
    cycle=120, min_green=10, max_green=60, yellow=4, all_red=1
)
ROADS: Final = ((Direction.NORTH, Direction.SOUTH), (Direction.EAST, Direction.WEST))

EXAMPLE_ACCIDENT: Final = Accident(
    junction_id=JunctionId("park"),
    movement_id=MovementId("east_straight_or_right"),
    starts_after=timedelta(minutes=3),
    duration=timedelta(minutes=9),
)


EXAMPLE_EMERGENCIES: Final = tuple(
    EmergencyCall(
        junction_id=JunctionId("station"),
        movement_id=MovementId("west_left"),
        after=timedelta(minutes=minute),
    )
    for minute in range(2, 62, 5)
)


@dataclass(frozen=True, slots=True)
class ScenarioOptions:
    """The example city, and what happens in it."""

    seed: int = 1
    accident: bool = False
    emergencies: bool = False
    missed_events: float = 0

    @classmethod
    def of(cls, options: Namespace) -> Self:
        """Read them from the command line."""
        return cls(
            seed=options.seed,
            accident=options.accident,
            emergencies=options.emergency,
            missed_events=options.missed_events / 100,
        )

    def junctions(self) -> list[Junction]:
        """Return the three junctions."""
        return [simulated.junction for simulated in example_city()]

    def roads(self) -> list[RoadLink]:
        """Return the main road."""
        return example_roads()

    def simulate(
        self,
        started_at: datetime,
        run_id: str = "sim",
        *,
        others: Sequence[SimulatedJunction] = (),
    ) -> TrafficSimulation:
        """Return its traffic, together with that of other junctions."""
        return TrafficSimulation(
            [*example_city(), *others],
            started_at,
            self.seed,
            links=example_roads(),
            accidents=[EXAMPLE_ACCIDENT] if self.accident else [],
            emergencies=EXAMPLE_EMERGENCIES if self.emergencies else [],
            missed_events=self.missed_events,
            run_id=run_id,
        )


class Scenario(Protocol):
    """A city that can be simulated."""

    def junctions(self) -> Sequence[Junction]:
        """Return the junctions of the city."""
        ...

    def roads(self) -> Sequence[RoadLink]:
        """Return the roads between them."""
        ...

    def simulate(self, started_at: datetime, run_id: str = "sim") -> TrafficSimulation:
        """Return its traffic. Events of different runs need other ids."""
        ...


def example_city() -> list[SimulatedJunction]:
    """Return three junctions along one main road, from north to south."""
    return [
        _four_way_junction("center", "צומת המרכז", north=11, south=3, side=3),
        _four_way_junction("station", "צומת התחנה", north=1, south=1, side=4),
        _four_way_junction("park", "צומת הפארק", north=1, south=6, side=2),
    ]


def example_roads() -> list[RoadLink]:
    """Return the main road between the junctions, in both directions."""
    southbound = _movement_id(Direction.NORTH, Turn.STRAIGHT_OR_RIGHT)
    northbound = _movement_id(Direction.SOUTH, Turn.STRAIGHT_OR_RIGHT)
    return [
        RoadLink(
            JunctionId(start), movement, JunctionId(end), movement, timedelta(seconds=time), 0.8
        )
        for movement, start, end, time in (
            (southbound, "center", "station", 30),
            (southbound, "station", "park", 40),
            (northbound, "park", "station", 40),
            (northbound, "station", "center", 30),
        )
    ]


def _four_way_junction(
    junction_id: str, name: str, *, north: float, south: float, side: float
) -> SimulatedJunction:
    movements = [
        Movement(
            movement_id=_movement_id(direction, turn),
            direction=direction,
            turn=turn,
            queue_capacity=8 if turn is Turn.LEFT else 20,
            max_flow_per_minute=6 if turn is Turn.LEFT else 12,
        )
        for direction in Direction
        for turn in Turn
    ]
    phases = [
        Phase(
            PhaseId(f"{road[0]}_{road[1]}_{turn}"),
            [_movement_id(direction, turn) for direction in road],
        )
        for road in ROADS
        for turn in Turn
    ]
    peaks = {Direction.NORTH: north, Direction.SOUTH: south}
    demand = {}
    for movement in movements:
        peak = peaks.get(movement.direction, side)
        if movement.turn is Turn.LEFT:
            peak /= 3
        demand[movement.movement_id] = Demand(quiet_per_minute=peak / 4, peak_per_minute=peak)
    return SimulatedJunction(
        Junction(JunctionId(junction_id), name, movements, phases, TIMING), demand
    )


def _movement_id(direction: Direction, turn: Turn) -> MovementId:
    return MovementId(f"{direction}_{turn}")
