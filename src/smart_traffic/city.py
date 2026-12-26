"""The example city together with all services that run it."""

from dataclasses import dataclass
from datetime import datetime

from smart_traffic.application.control import ControlPolicy
from smart_traffic.bootstrap import Application, build_application, build_control
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.simulator.clock import SimulatedClock
from smart_traffic.simulator.runner import SimulationRunner
from smart_traffic.simulator.scenario import Scenario
from smart_traffic.simulator.simulation import TrafficSimulation


@dataclass(frozen=True, slots=True)
class City:
    """A simulated city that is ready to run."""

    application: Application
    simulation: TrafficSimulation
    clock: SimulatedClock
    runner: SimulationRunner


def build_city(
    database: Database,
    started_at: datetime,
    scenario: Scenario,
    policy: ControlPolicy,
) -> City:
    """Store the junctions of the example city in a new database and connect them."""
    clock = SimulatedClock(started_at)
    simulation = scenario.simulate(started_at)
    database.migrate()
    application = build_application(database, clock)
    for junction in scenario.junctions():
        application.junctions.add(junction)
    for road in scenario.roads():
        application.roads.add(road)
    control = build_control(database, clock, policy)
    runner = SimulationRunner(
        simulation, clock, application.ingestion, application.analysis, control
    )
    return City(application, simulation, clock, runner)
