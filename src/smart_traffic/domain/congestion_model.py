"""The formula that turns traffic measurements into congestion."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from smart_traffic.domain.congestion import (
    JunctionCongestion,
    MovementCongestion,
    TrafficMeasurement,
)
from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Movement
from smart_traffic.domain.validation import require_at_least, require_positive


@dataclass(frozen=True, slots=True)
class CongestionModel:
    """Weights and limits of the congestion formula.

    Attributes:
        queue_weight: Share of the queue length in the load of a movement.
        wait_weight: Share of the longest wait.
        flow_weight: Share of the arrival rate.
        critical_wait: Wait that counts as fully congested.
        busiest_movement_weight: Share of the busiest movement in the load of the
            junction. The rest is the average, so that one blocked movement is not
            hidden by several empty ones.
    """

    queue_weight: float = 0.5
    wait_weight: float = 0.3
    flow_weight: float = 0.2
    critical_wait: timedelta = timedelta(seconds=120)
    busiest_movement_weight: float = 0.7

    def __post_init__(self) -> None:
        weights = (self.queue_weight, self.wait_weight, self.flow_weight)
        for weight in (*weights, self.busiest_movement_weight):
            require_at_least("weight", weight, 0)
        if not math.isclose(sum(weights), 1):
            raise InvalidValueError(f"load weights must add up to 1, got {sum(weights)}")
        if self.busiest_movement_weight > 1:
            raise InvalidValueError("busiest_movement_weight must not be above 1")
        require_positive("critical_wait", self.critical_wait.total_seconds())

    def assess(
        self,
        junction: Junction,
        measurements: Mapping[MovementId, TrafficMeasurement],
        measured_at: datetime,
    ) -> JunctionCongestion:
        """Return the congestion of a junction from one measurement per movement."""
        expected = {movement.movement_id for movement in junction.movements}
        if measurements.keys() != expected:
            mismatch = sorted(measurements.keys() ^ expected)
            raise InvalidValueError(f"measurements do not match the movements: {mismatch}")
        movements = tuple(
            MovementCongestion(
                movement_id=movement.movement_id,
                measurement=measurements[movement.movement_id],
                load=self._movement_load(movement, measurements[movement.movement_id]),
            )
            for movement in junction.movements
        )
        return JunctionCongestion(
            junction_id=junction.junction_id,
            measured_at=measured_at,
            load=self._junction_load([movement.load for movement in movements]),
            movements=movements,
        )

    def _movement_load(self, movement: Movement, measurement: TrafficMeasurement) -> float:
        queue = min(measurement.queue_length / movement.queue_capacity, 1.0)
        wait = min(measurement.longest_wait / self.critical_wait, 1.0)
        flow = min(measurement.flow_per_minute / movement.max_flow_per_minute, 1.0)
        return self.queue_weight * queue + self.wait_weight * wait + self.flow_weight * flow

    def _junction_load(self, loads: list[float]) -> float:
        average = sum(loads) / len(loads)
        return (
            self.busiest_movement_weight * max(loads) + (1 - self.busiest_movement_weight) * average
        )
