"""Feeds the simulated sensors into the real ingestion, analysis and control."""

from collections.abc import Callable
from datetime import timedelta
from typing import Final

from smart_traffic.application.analysis import AnalysisService
from smart_traffic.application.control import SignalControlService
from smart_traffic.application.ingestion import IngestionService
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.simulator.clock import SimulatedClock
from smart_traffic.simulator.simulation import STEP, TrafficSimulation

ANALYSIS_INTERVAL: Final = timedelta(seconds=10)


class SimulationRunner:
    """Runs a simulation through the same services that real sensors would use."""

    def __init__(
        self,
        simulation: TrafficSimulation,
        clock: SimulatedClock,
        ingestion: IngestionService,
        analysis: AnalysisService,
        control: SignalControlService,
    ) -> None:
        self._simulation = simulation
        self._clock = clock
        self._ingestion = ingestion
        self._analysis = analysis
        self._control = control
        self._steps = 0

    def step(self, *, analyze_now: bool = False) -> list[JunctionCongestion] | None:
        """Simulate one second and return the analysis, if it was due or asked for."""
        events = self._simulation.step(self._control.tick())
        self._clock.current = self._simulation.now
        for event in events:
            self._ingestion.ingest(event)
        self._steps += 1
        return self._analysis.analyze_all() if analyze_now or self._is_analysis_due() else None

    def run(
        self,
        duration: timedelta,
        on_analysis: Callable[[list[JunctionCongestion]], None] = lambda _: None,
        after_step: Callable[[], None] = lambda: None,
    ) -> None:
        """Simulate for the given time.

        Args:
            duration: Simulated time to run, in whole steps of one second.
            on_analysis: Receives the congestion of all junctions, worst first.
            after_step: Called after every simulated second, to control the pace.
        """
        for _ in range(duration // STEP):
            results = self.step()
            if results is not None:
                on_analysis(results)
            after_step()

    def _is_analysis_due(self) -> bool:
        return self._steps * STEP % ANALYSIS_INTERVAL == timedelta(0)
