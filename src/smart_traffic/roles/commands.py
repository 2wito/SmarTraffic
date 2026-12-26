"""Commands that start the city as separate services."""

import argparse
import logging
import os
import signal
import sys
import threading
from collections.abc import Callable
from contextlib import closing
from typing import TYPE_CHECKING, Final

import uvicorn

from smart_traffic.api.app import create_app
from smart_traffic.api.schemas import FASTEST_SPEED, SLOWEST_SPEED
from smart_traffic.application.city import CityPart, CityState
from smart_traffic.application.ports import Clock
from smart_traffic.bootstrap import build_application
from smart_traffic.infrastructure.clock import PeriodicSynchronizer, ReliableClock, TimeSource
from smart_traffic.infrastructure.messaging.outbox import Outbox
from smart_traffic.infrastructure.messaging.sqs import (
    SqsEventConsumer,
    SqsEventPublisher,
    connect,
)
from smart_traffic.infrastructure.postgres.city_repository import CityRepository
from smart_traffic.infrastructure.postgres.database import PostgresDatabase, PostgresPool
from smart_traffic.recording.commands import read_scenario
from smart_traffic.recording.recording import InvalidRecordingError
from smart_traffic.recording.zurich import JUNCTION
from smart_traffic.roles.connector import ConnectorRole, WrongCityError
from smart_traffic.roles.controller import ControllerRole
from smart_traffic.roles.dashboard import RemoteCity
from smart_traffic.roles.ingest import IngestRole
from smart_traffic.roles.service import LifeSign, Role, run_service
from smart_traffic.simulator.scenario import example_city, example_roads

if TYPE_CHECKING:
    from argparse import _SubParsersAction

NAMES: Final = frozenset({"prepare", "dashboard", "check-alive", *CityPart})

# Not options, because everybody on the computer can see the options of a process.
DATABASE_VARIABLE: Final = "SMART_TRAFFIC_DATABASE_URL"
QUEUE_VARIABLE: Final = "SMART_TRAFFIC_QUEUE_URL"
REJECTED_QUEUE_VARIABLE: Final = "SMART_TRAFFIC_REJECTED_QUEUE_URL"


class MissingVariableError(Exception):
    """An environment variable that a service needs is not set."""


def add_to(
    commands: "_SubParsersAction[argparse.ArgumentParser]",
) -> argparse.ArgumentParser:
    """Add the commands and return the one of the connector, which simulates traffic."""
    prepare = commands.add_parser("prepare", help="create the city in the shared database")
    prepare.add_argument("--speed", type=float, default=10, help="1 is real time")
    prepare.add_argument(
        "--city", choices=("example", "zurich"), default="example", help="junctions to create"
    )
    commands.add_parser(CityPart.INGEST, help="store the events from the queue")
    commands.add_parser(CityPart.CONTROLLER, help="measure the traffic and run the lights")
    commands.add_parser("dashboard", help="show the city that the services run")
    check = commands.add_parser("check-alive", help="tell whether a service here is stuck")
    check.add_argument("part", type=CityPart, choices=list(CityPart))
    return commands.add_parser(CityPart.CONNECTOR, help="send simulated traffic to the queue")


def execute(options: argparse.Namespace, source: TimeSource) -> int:
    """Run one of the commands and return its exit code."""
    # A service is watched through its log, so it tells more than the other commands.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
        force=True,
    )
    logging.getLogger("botocore").setLevel(logging.WARNING)
    try:
        if options.command == "check-alive":
            return 0 if LifeSign(options.part).is_recent() else 1
        url = _read_variable(DATABASE_VARIABLE)
        if options.command == "prepare":
            return _prepare(options, url, ReliableClock(source))
        clock = ReliableClock(source)
        with PeriodicSynchronizer(clock):
            if options.command == "dashboard":
                return _show_dashboard(url, clock)
            return _run_part(CityPart(options.command), options, url, clock)
    except (InvalidRecordingError, WrongCityError) as error:
        print(error, file=sys.stderr)
        return 2
    except MissingVariableError as error:
        print(f"The environment variable {error} is not set.", file=sys.stderr)
        return 2


def _read_variable(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise MissingVariableError(name)
    return value


def _prepare(options: argparse.Namespace, url: str, clock: Clock) -> int:
    if not SLOWEST_SPEED <= options.speed <= FASTEST_SPEED:
        print(f"The speed must be from {SLOWEST_SPEED} to {FASTEST_SPEED}.", file=sys.stderr)
        return 2
    now = clock.now()
    with closing(PostgresDatabase.connect(url)) as database:
        database.migrate()
        with database.transaction():
            application = build_application(database, clock)
            if not application.junctions.list_all():
                if options.city == "zurich":
                    application.junctions.add(JUNCTION)
                else:
                    for simulated in example_city():
                        application.junctions.add(simulated.junction)
                    for road in example_roads():
                        application.roads.add(road)
            CityRepository(database).create(CityState(now, now, now, now, options.speed))
    print("The city is ready.")
    return 0


def _show_dashboard(url: str, clock: Clock) -> int:
    pool = PostgresPool(url)
    pool.open()
    app = create_app(RemoteCity(pool, clock))
    with closing(pool):
        # Runs in a container, which decides who may connect.
        uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")
    return 0


def _run_part(part: CityPart, options: argparse.Namespace, url: str, clock: Clock) -> int:
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())

    def run(start: Callable[[PostgresDatabase], Role]) -> None:
        run_service(part, url, start, stop, LifeSign(part))

    if part is CityPart.CONTROLLER:
        run(lambda database: ControllerRole(database, clock))
        return 0
    queue_url = _read_variable(QUEUE_VARIABLE)
    if part is CityPart.INGEST:
        consumer = SqsEventConsumer(connect(), queue_url, os.environ.get(REJECTED_QUEUE_VARIABLE))
        run(lambda database: IngestRole(database, clock, consumer))
        return 0
    scenario = read_scenario(options)
    with Outbox(SqsEventPublisher(connect(), queue_url)) as outbox:
        run(lambda database: ConnectorRole(database, clock, outbox, scenario))
    return 0
