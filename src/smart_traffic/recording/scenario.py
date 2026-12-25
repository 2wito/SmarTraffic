"""A city whose vehicles are the recorded ones."""

from dataclasses import dataclass
from datetime import datetime

from smart_traffic.domain.junction import Junction
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.recording.recording import Recording, WeeklyDemand
from smart_traffic.recording.zurich import JUNCTION
from smart_traffic.simulator.simulation import SimulatedJunction, TrafficSimulation


@dataclass(frozen=True, slots=True)
class RecordedScenario:
    """The junction in Zurich. Its lights are ours, its arrivals are real."""

    recording: Recording

    def junctions(self) -> list[Junction]:
        """Return the only junction."""
        return [JUNCTION]

    def roads(self) -> list[RoadLink]:
        """Return nothing, because the neighbours are unknown."""
        return []

    def simulate(self, started_at: datetime, run_id: str = "sim") -> TrafficSimulation:
        """Return its traffic, at the weekday and the time of day of the city."""
        demand = {
            movement: WeeklyDemand(
                arrivals, self.recording.started_at, self.recording.seconds, started_at
            )
            for movement, arrivals in self.recording.arrivals.items()
        }
        return TrafficSimulation(
            [SimulatedJunction(JUNCTION, demand)], started_at, seed=1, run_id=run_id
        )
