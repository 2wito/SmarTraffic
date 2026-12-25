"""The example city: three four-way junctions with different traffic."""

from datetime import timedelta
from typing import Final

from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.signal import Phase, SignalTiming
from smart_traffic.simulator.demand import Demand
from smart_traffic.simulator.simulation import Accident, SimulatedJunction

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


def example_city() -> list[SimulatedJunction]:
    """Return a busy, a medium and a quiet junction."""
    return [
        _four_way_junction("center", "צומת המרכז", main_road_peak=11, side_road_peak=3),
        _four_way_junction("station", "צומת התחנה", main_road_peak=6, side_road_peak=4),
        _four_way_junction("park", "צומת הפארק", main_road_peak=2, side_road_peak=2),
    ]


def _four_way_junction(
    junction_id: str, name: str, main_road_peak: float, side_road_peak: float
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
    main_road, _ = ROADS
    demand = {}
    for movement in movements:
        peak = main_road_peak if movement.direction in main_road else side_road_peak
        if movement.turn is Turn.LEFT:
            peak /= 3
        demand[movement.movement_id] = Demand(quiet_per_minute=peak / 4, peak_per_minute=peak)
    return SimulatedJunction(
        Junction(JunctionId(junction_id), name, movements, phases, TIMING), demand
    )


def _movement_id(direction: Direction, turn: Turn) -> MovementId:
    return MovementId(f"{direction}_{turn}")
