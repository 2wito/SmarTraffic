"""The recorded junction as a part of the city."""

from dataclasses import dataclass
from datetime import datetime

from smart_traffic.domain.junction import Junction
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.recording.recording import Recording, WeeklyDemand
from smart_traffic.recording.zurich import JUNCTION
from smart_traffic.simulator.scenario import ScenarioOptions
from smart_traffic.simulator.simulation import SimulatedJunction, TrafficSimulation


@dataclass(frozen=True, slots=True)
class CityWithZurich:
    """The example city, and beside it the junction in Zurich with its real arrivals."""

    city: ScenarioOptions
    recording: Recording

    def junctions(self) -> list[Junction]:
        """Return all junctions. No road leads to Zurich."""
        return [*self.city.junctions(), JUNCTION]

    def roads(self) -> list[RoadLink]:
        """Return the roads of the example city."""
        return self.city.roads()

    def simulate(self, started_at: datetime, run_id: str = "sim") -> TrafficSimulation:
        """Return the traffic. In Zurich it is that of the same weekday and time of day."""
        demand = {
            movement: WeeklyDemand(
                arrivals, self.recording.started_at, self.recording.seconds, started_at
            )
            for movement, arrivals in self.recording.arrivals.items()
        }
        return self.city.simulate(started_at, run_id, others=[SimulatedJunction(JUNCTION, demand)])
