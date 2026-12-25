"""The physical behaviour of the vehicles in one movement."""

from datetime import timedelta
from random import Random
from typing import Final

from smart_traffic.domain.movement import Movement
from smart_traffic.domain.sensor_event import SensorEventType
from smart_traffic.simulator.demand import Demand

HEADWAY: Final = timedelta(seconds=2)
"""Time between two vehicles crossing the stop line on green."""

type Observation = tuple[timedelta, SensorEventType]


class Lane:
    """Vehicles that arrive at random and leave one by one on green."""

    def __init__(self, movement: Movement, demand: Demand, random: Random) -> None:
        self._movement = movement
        self._demand = demand
        self._random = random
        self._next_arrival = demand.next_arrival(timedelta(0), random)
        self._next_departure = timedelta(0)
        self.waiting = 0
        self.turned_away = 0

    def advance(self, start: timedelta, end: timedelta, *, can_leave: bool) -> list[Observation]:
        """Move the lane from ``start`` to ``end`` and return what sensors see."""
        observations: list[Observation] = []
        if can_leave and self.waiting and start >= self._next_departure:
            self.waiting -= 1
            self._next_departure = start + HEADWAY
            observations.append((start, SensorEventType.VEHICLE_DEPARTED))
        while self._next_arrival < end:
            if self.waiting < self._movement.queue_capacity:
                self.waiting += 1
                observations.append((self._next_arrival, SensorEventType.VEHICLE_ARRIVED))
            else:
                self.turned_away += 1
            self._next_arrival = self._demand.next_arrival(self._next_arrival, self._random)
        return observations
