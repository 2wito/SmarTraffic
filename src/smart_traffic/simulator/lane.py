"""The physical behaviour of the vehicles in one movement."""

from collections import deque
from dataclasses import dataclass
from datetime import timedelta
from heapq import heappop, heappush
from random import Random
from typing import Final

from smart_traffic.domain.movement import Movement
from smart_traffic.domain.sensor_event import SensorEventType
from smart_traffic.simulator.demand import Arrivals

HEADWAY: Final = timedelta(seconds=2)
"""Time between two vehicles crossing the stop line on green."""

UNNOTICED_WAIT: Final = timedelta(seconds=5)
"""A vehicle that waits longer than this had to stop."""

type Observation = tuple[timedelta, SensorEventType]


@dataclass(slots=True)
class WaitStatistics:
    """How long the vehicles that already left had waited."""

    vehicles: int = 0
    stopped: int = 0
    total_wait: timedelta = timedelta(0)

    def add(self, wait: timedelta) -> None:
        """Include one more vehicle."""
        self.vehicles += 1
        self.stopped += wait > UNNOTICED_WAIT
        self.total_wait += wait

    def include(self, other: "WaitStatistics") -> None:
        """Include all vehicles of another lane."""
        self.vehicles += other.vehicles
        self.stopped += other.stopped
        self.total_wait += other.total_wait


@dataclass(frozen=True, slots=True, order=True)
class _Vehicle:
    arrived_at: timedelta
    came_from_junction: bool = False


class Lane:
    """Vehicles that arrive at random and leave one by one on green."""

    def __init__(self, movement: Movement, demand: Arrivals, random: Random) -> None:
        self._movement = movement
        self._demand = demand
        self._random = random
        self._next_arrival = demand.next_arrival(timedelta(0), random)
        self._on_the_way: list[timedelta] = []
        self._next_departure = timedelta(0)
        self._queue: deque[_Vehicle] = deque()
        self.turned_away = 0
        self.served = 0
        self.total_wait = timedelta(0)
        self.longest_wait = timedelta(0)
        self.from_junction = WaitStatistics()

    @property
    def waiting(self) -> int:
        """Number of vehicles in the queue."""
        return len(self._queue)

    def expect(self, arrival: timedelta) -> None:
        """Announce a vehicle that left another junction and arrives later."""
        heappush(self._on_the_way, arrival)

    def possible_change(self, change: int) -> int:
        """Return how many vehicles could be added, or removed if it is negative."""
        return max(-self.waiting, min(change, self._movement.queue_capacity - self.waiting))

    def add_waiting(self, count: int, moment: timedelta) -> int:
        """Put vehicles at the end of the queue and return how many found room."""
        added = min(count, self._movement.queue_capacity - self.waiting)
        self._queue.extend(_Vehicle(moment) for _ in range(added))
        return added

    def remove_waiting(self, count: int) -> int:
        """Take vehicles from the front of the queue and return how many there were."""
        removed = min(count, self.waiting)
        for _ in range(removed):
            self._queue.popleft()
        return removed

    def advance(self, start: timedelta, end: timedelta, *, can_leave: bool) -> list[Observation]:
        """Move the lane from ``start`` to ``end`` and return what sensors see."""
        observations: list[Observation] = []
        if can_leave and self._queue and start >= self._next_departure:
            self._leave(start)
            observations.append((start, SensorEventType.VEHICLE_DEPARTED))
        for vehicle in self._arrivals_before(end):
            if self.waiting < self._movement.queue_capacity:
                self._queue.append(vehicle)
                observations.append((vehicle.arrived_at, SensorEventType.VEHICLE_ARRIVED))
            else:
                self.turned_away += 1
        self.total_wait += sum(
            (end - max(vehicle.arrived_at, start) for vehicle in self._queue), timedelta(0)
        )
        if self._queue:
            self.longest_wait = max(self.longest_wait, end - self._queue[0].arrived_at)
        return observations

    def _leave(self, moment: timedelta) -> None:
        vehicle = self._queue.popleft()
        self._next_departure = moment + HEADWAY
        self.served += 1
        if vehicle.came_from_junction:
            self.from_junction.add(moment - vehicle.arrived_at)

    def _arrivals_before(self, end: timedelta) -> list[_Vehicle]:
        arrivals = []
        while self._next_arrival < end:
            arrivals.append(_Vehicle(self._next_arrival))
            self._next_arrival = self._demand.next_arrival(self._next_arrival, self._random)
        while self._on_the_way and self._on_the_way[0] < end:
            arrivals.append(_Vehicle(heappop(self._on_the_way), came_from_junction=True))
        return sorted(arrivals)
