"""The example city together with all services that run it."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from smart_traffic.application.control import ControlPolicy
from smart_traffic.bootstrap import Application, build_application, build_control
from smart_traffic.simulator.clock import SimulatedClock
from smart_traffic.simulator.runner import SimulationRunner
from smart_traffic.simulator.scenario import (
    ScenarioOptions,
    example_city,
    example_roads,
    simulate_example_city,
)
from smart_traffic.simulator.simulation import TrafficSimulation


@dataclass(frozen=True, slots=True)
class City:
    """A simulated city that is ready to run."""

    application: Application
    simulation: TrafficSimulation
    clock: SimulatedClock
    runner: SimulationRunner


def build_city(
    connection: sqlite3.Connection,
    started_at: datetime,
    scenario: ScenarioOptions,
    policy: ControlPolicy,
) -> City:
    """Store the junctions of the example city in a new database and connect them."""
    clock = SimulatedClock(started_at)
    simulation = simulate_example_city(started_at, scenario)
    application = build_application(connection, clock)
    for simulated in example_city():
        application.junctions.add(simulated.junction)
    for road in example_roads():
        application.roads.add(road)
    control = build_control(connection, clock, policy)
    runner = SimulationRunner(
        simulation, clock, application.ingestion, application.analysis, control
    )
    return City(application, simulation, clock, runner)
