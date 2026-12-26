"""Compares our lights with those that really worked at the recorded junction.

Every kind of lights gets the same vehicles and the same time lost between greens. Trams
stop the real lights but not ours, so the time during and after a tram does not count.
"""

from bisect import bisect_right
from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from smart_traffic.application.control import ControlPolicy, FixedTiming
from smart_traffic.bootstrap import build_application, build_control
from smart_traffic.domain.identifiers import MovementId
from smart_traffic.infrastructure.sqlite.database import SqliteDatabase
from smart_traffic.recording.recording import SECOND, Interval, RecordedDemand, Recording
from smart_traffic.recording.zurich import DAY_LENGTH, JUNCTION, USUAL_GREENS
from smart_traffic.simulator.clock import SimulatedClock
from smart_traffic.simulator.runner import SimulationRunner
from smart_traffic.simulator.simulation import SimulatedJunction, TrafficSimulation


class RecordedLights(StrEnum):
    """The ways to control the lights that are compared."""

    REAL = "real, as recorded"
    EQUAL = "fixed, equal"
    USUAL = "fixed, usual times"
    SMART = "smart"


POLICIES: Final[Mapping[RecordedLights, ControlPolicy]] = {
    RecordedLights.EQUAL: ControlPolicy(is_adaptive=False),
    RecordedLights.USUAL: ControlPolicy(
        is_adaptive=False, fixed_timings={JUNCTION.junction_id: FixedTiming(USUAL_GREENS)}
    ),
    RecordedLights.SMART: ControlPolicy(),
}


@dataclass(slots=True)
class LaneWait:
    """Waiting in one lane, outside of disturbed times."""

    vehicles: int = 0
    seconds: int = 0

    @property
    def average(self) -> float:
        """Seconds that an average vehicle waited."""
        return self.seconds / self.vehicles if self.vehicles else 0


@dataclass(slots=True)
class RecordedResult:
    """The waits with one kind of lights."""

    lanes: dict[MovementId, LaneWait] = field(default_factory=dict)

    @property
    def total(self) -> LaneWait:
        """All lanes together."""
        return LaneWait(
            sum(lane.vehicles for lane in self.lanes.values()),
            sum(lane.seconds for lane in self.lanes.values()),
        )


def compare_with_recording(
    recording: Recording, days: Iterable[datetime], length: timedelta = DAY_LENGTH
) -> dict[RecordedLights, RecordedResult]:
    """Simulate the days with every kind of lights."""
    results = {lights: RecordedResult() for lights in RecordedLights}
    for day in days:
        for lights, result in results.items():
            _simulate(recording, day, length, POLICIES.get(lights), result)
    return results


def _simulate(
    recording: Recording,
    day: datetime,
    length: timedelta,
    policy: ControlPolicy | None,
    result: RecordedResult,
) -> None:
    begin = (day - recording.started_at) // SECOND
    end = begin + length // SECOND
    demand = {
        movement: RecordedDemand(arrivals, begin)
        for movement, arrivals in recording.arrivals.items()
    }
    simulation = TrafficSimulation([SimulatedJunction(JUNCTION, demand)], day, seed=1)
    clock = SimulatedClock(day)
    with (
        TemporaryDirectory() as directory,
        closing(SqliteDatabase(Path(directory) / "recording.db")) as database,
    ):
        database.migrate()
        application = build_application(database, clock)
        application.junctions.add(JUNCTION)
        runner = None
        if policy is not None:
            control = build_control(database, clock, policy)
            runner = SimulationRunner(
                simulation, clock, application.ingestion, application.analysis, control
            )
        for second in range(begin, end):
            if runner is None:
                greens = frozenset(
                    name for name, times in recording.greens.items() if _covers(times, second)
                )
                simulation.step({JUNCTION.junction_id: greens})
            else:
                runner.step()
            if not _covers(recording.disturbed, second):
                for (_, movement), lane in simulation.lanes.items():
                    result.lanes.setdefault(movement, LaneWait()).seconds += lane.waiting
    for movement, arrivals in recording.arrivals.items():
        first, last = bisect_right(arrivals, begin), bisect_right(arrivals, end - 1)
        result.lanes.setdefault(movement, LaneWait()).vehicles += sum(
            not _covers(recording.disturbed, second) for second in arrivals[first:last]
        )


def _covers(intervals: tuple[Interval, ...], second: int) -> bool:
    index = bisect_right(intervals, second, key=lambda interval: interval[0]) - 1
    return index >= 0 and second < intervals[index][1]
