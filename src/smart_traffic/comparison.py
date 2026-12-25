"""Measures how much the smart lights help, on the same traffic."""

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from smart_traffic.application.control import ControlPolicy, FixedTiming
from smart_traffic.city import build_city
from smart_traffic.domain.identifiers import JunctionId
from smart_traffic.infrastructure.sqlite.connection import open_connection
from smart_traffic.simulator.lane import Lane, WaitStatistics
from smart_traffic.simulator.scenario import ScenarioOptions

# The best of twelve plans that were tried on this traffic: more time for the main
# road, and starts that match the travel time southwards.
PLANNED_GREENS: Final = tuple(timedelta(seconds=green) for green in (54, 14, 20, 12))
PLANNED_TIMINGS: Final = {
    JunctionId(name): FixedTiming(PLANNED_GREENS, timedelta(seconds=offset))
    for name, offset in (("center", 0), ("station", 30), ("park", 70))
}
ANY_DAY: Final = datetime(2026, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class TrafficResult:
    """What the vehicles of a junction experienced.

    Taken from the simulated vehicles, and not from what the system measured.

    Attributes:
        vehicles: Vehicles that found room in the junction.
        total_wait: Their waiting time together.
        longest_wait: The longest wait of a single vehicle.
        turned_away: Vehicles that found the road full. Their wait is unknown, so
            the average looks better than it is where this number is high.
    """

    vehicles: int = 0
    total_wait: timedelta = timedelta(0)
    longest_wait: timedelta = timedelta(0)
    turned_away: int = 0

    @property
    def average_wait(self) -> timedelta:
        """The wait of an average vehicle, or zero without vehicles."""
        return self.total_wait / self.vehicles if self.vehicles else timedelta(0)

    def including(self, lane: Lane) -> "TrafficResult":
        """Return the result with the vehicles of one more lane."""
        return TrafficResult(
            vehicles=self.vehicles + lane.served + lane.waiting,
            total_wait=self.total_wait + lane.total_wait,
            longest_wait=max(self.longest_wait, lane.longest_wait),
            turned_away=self.turned_away + lane.turned_away,
        )


@dataclass(slots=True)
class CityResult:
    """The results of one way to control the lights.

    Attributes:
        junctions: What the vehicles experienced at each junction.
        main_road: Waits of the vehicles that came from another junction. The green
            wave is meant for them.
        alerts: Number of alerts that were raised.
    """

    junctions: dict[JunctionId, TrafficResult] = field(default_factory=dict)
    main_road: WaitStatistics = field(default_factory=WaitStatistics)
    alerts: int = 0

    @property
    def total(self) -> TrafficResult:
        """The results of all junctions together."""
        results = self.junctions.values()
        return TrafficResult(
            vehicles=sum(item.vehicles for item in results),
            total_wait=sum((item.total_wait for item in results), timedelta(0)),
            longest_wait=max((item.longest_wait for item in results), default=timedelta(0)),
            turned_away=sum(item.turned_away for item in results),
        )


class Lights(StrEnum):
    """The ways to control the lights that are compared."""

    FIXED = "fixed, equal"
    PLANNED = "fixed, planned"
    SMART = "smart"
    GREEN_WAVE = "smart + wave"


POLICIES: Final = {
    Lights.FIXED: ControlPolicy(is_adaptive=False),
    Lights.PLANNED: ControlPolicy(is_adaptive=False, fixed_timings=PLANNED_TIMINGS),
    Lights.SMART: ControlPolicy(has_green_wave=False),
    Lights.GREEN_WAVE: ControlPolicy(),
}


def compare_controls(
    scenario: ScenarioOptions, duration: timedelta, runs: int
) -> dict[Lights, CityResult]:
    """Simulate the scenario several times, each time with other vehicles."""
    scenarios = [replace(scenario, seed=scenario.seed + run) for run in range(runs)]
    return {lights: _measure(scenarios, duration, POLICIES[lights]) for lights in Lights}


def _measure(
    scenarios: Iterable[ScenarioOptions], duration: timedelta, policy: ControlPolicy
) -> CityResult:
    result = CityResult()
    for scenario in scenarios:
        with (
            TemporaryDirectory() as directory,
            closing(open_connection(Path(directory) / "comparison.db")) as connection,
        ):
            city = build_city(connection, ANY_DAY, scenario, policy)
            city.runner.run(duration)
            result.alerts += city.application.alerts.count()
            for (junction_id, _), lane in city.simulation.lanes.items():
                so_far = result.junctions.get(junction_id, TrafficResult())
                result.junctions[junction_id] = so_far.including(lane)
                result.main_road.include(lane.from_junction)
    return result
