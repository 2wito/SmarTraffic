"""Command line: ``python -m smart_traffic``."""

import argparse
import logging
import math
import sys
import time
from collections.abc import Sequence
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from smart_traffic.api.app import create_app
from smart_traffic.bootstrap import Application, build_application
from smart_traffic.domain.congestion import MAX_SCORE, JunctionCongestion
from smart_traffic.infrastructure.clock import (
    PeriodicSynchronizer,
    ReliableClock,
    TimeSource,
    read_monotonic_ns,
    read_wall_clock,
)
from smart_traffic.infrastructure.ntp import NtpTimeSource
from smart_traffic.infrastructure.sqlite.connection import open_connection
from smart_traffic.live import LiveCity
from smart_traffic.simulator.clock import SimulatedClock
from smart_traffic.simulator.runner import SimulationRunner
from smart_traffic.simulator.scenario import EXAMPLE_ACCIDENT, example_city
from smart_traffic.simulator.simulation import STEP, TrafficSimulation

REPORT_INTERVAL = timedelta(minutes=1)
LONGEST_SIMULATION_MINUTES = 24 * 60
FASTEST_LIVE_SPEED = 100
HIGHEST_PORT = 65_535
LOCAL_HOST = "127.0.0.1"


def main(arguments: Sequence[str] | None = None, source: TimeSource | None = None) -> int:
    """Run a command and return its exit code."""
    options = _parse(arguments)
    source = source or NtpTimeSource()
    # The report already shows alerts, so only real failures are logged.
    logging.basicConfig(level=logging.ERROR)
    try:
        if options.command == "check-clock":
            return _check_clock(source)
        if options.command == "serve":
            return _serve(options, source)
        return _simulate(options, source)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130


def _parse(arguments: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="smart_traffic")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-clock", help="compare this computer with internet time")
    serve = commands.add_parser("serve", help="show the example junctions in the browser")
    serve.add_argument("--port", type=_port, default=8000, help="port on this computer")
    serve.add_argument("--speed", type=_live_speed, default=10, help="1 is real time")
    serve.add_argument("--seed", type=int, default=1, help="same seed, same vehicles")
    serve.add_argument("--accident", action="store_true", help="block a road for 9 minutes")
    simulate = commands.add_parser("simulate", help="run three example junctions")
    simulate.add_argument("--minutes", type=_minutes, default=20, help="simulated minutes")
    simulate.add_argument("--speed", type=_speed, default=60, help="times faster than real time")
    simulate.add_argument("--seed", type=int, default=1, help="same seed, same vehicles")
    simulate.add_argument("--accident", action="store_true", help="block a road for 9 minutes")
    simulate.add_argument("--database", type=Path, help="new file in which to keep the data")
    return parser.parse_args(arguments)


def _minutes(text: str) -> int:
    minutes = int(text)
    if not 1 <= minutes <= LONGEST_SIMULATION_MINUTES:
        raise argparse.ArgumentTypeError(f"must be from 1 to {LONGEST_SIMULATION_MINUTES}")
    return minutes


def _speed(text: str) -> float:
    speed = float(text)
    if not math.isfinite(speed) or speed <= 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return speed


def _live_speed(text: str) -> float:
    speed = _speed(text)
    if not 1 <= speed <= FASTEST_LIVE_SPEED:
        raise argparse.ArgumentTypeError(f"must be from 1 to {FASTEST_LIVE_SPEED}")
    return speed


def _port(text: str) -> int:
    port = int(text)
    if not 1 <= port <= HIGHEST_PORT:
        raise argparse.ArgumentTypeError(f"must be from 1 to {HIGHEST_PORT}")
    return port


def _serve(options: argparse.Namespace, source: TimeSource) -> int:
    print("Checking the time...", flush=True)
    real_clock = ReliableClock(source)
    with (
        TemporaryDirectory() as directory,
        PeriodicSynchronizer(real_clock),
        LiveCity(
            Path(directory) / "live.db",
            real_clock,
            speed=options.speed,
            seed=options.seed,
            accident=options.accident,
        ) as city,
    ):
        print(f"Open http://{LOCAL_HOST}:{options.port} (Ctrl+C stops)", flush=True)
        # Only this computer can connect: there is no login.
        uvicorn.run(create_app(city), host=LOCAL_HOST, port=options.port, log_level="error")
    return 0


def _check_clock(source: TimeSource) -> int:
    reading = source.read()
    if reading is None:
        print("Internet time is not available, or the servers do not agree.")
        return 1
    since_reading = timedelta(microseconds=(read_monotonic_ns() - reading.monotonic_ns) // 1000)
    difference = read_wall_clock() - (reading.utc + since_reading)
    print(f"Internet time:  {reading.utc:%Y-%m-%d %H:%M:%S} UTC")
    print(f"This computer is off by {difference.total_seconds():+.3f} seconds.")
    return 0


def _simulate(options: argparse.Namespace, source: TimeSource) -> int:
    if options.database is None:
        with TemporaryDirectory() as directory:
            _run_simulation(options, source, Path(directory) / "simulation.db")
        return 0
    if options.database.exists():
        print(f"{options.database} already exists. Choose a new file name.", file=sys.stderr)
        return 2
    if not options.database.parent.is_dir():
        print(f"The folder {options.database.parent} does not exist.", file=sys.stderr)
        return 2
    _run_simulation(options, source, options.database)
    return 0


def _run_simulation(options: argparse.Namespace, source: TimeSource, database: Path) -> None:
    duration = timedelta(minutes=options.minutes)
    # The simulated period ends now, so the stored data is never in the future.
    started_at = ReliableClock(source).now() - duration
    clock = SimulatedClock(started_at)
    city = example_city()
    accidents = [EXAMPLE_ACCIDENT] if options.accident else []
    simulation = TrafficSimulation(city, started_at, options.seed, accidents)

    with closing(open_connection(database)) as connection:
        application = build_application(connection, clock)
        for simulated in city:
            application.junctions.add(simulated.junction)

        def report(results: list[JunctionCongestion]) -> None:
            elapsed = clock.now() - started_at
            if elapsed % REPORT_INTERVAL == timedelta(0):
                print(_format_report(elapsed, results, application), flush=True)

        runner = SimulationRunner(simulation, clock, application.ingestion, application.analysis)
        pause_seconds = STEP.total_seconds() / options.speed
        runner.run(duration, report, after_step=lambda: time.sleep(pause_seconds))


def _format_report(
    elapsed: timedelta, results: list[JunctionCongestion], application: Application
) -> str:
    lines = [f"Minute {elapsed // timedelta(minutes=1)}"]
    for result in sorted(results, key=lambda result: result.junction_id):
        busiest = result.by_priority[0]
        bar = "#" * round(result.score.value)
        lines.append(
            f"  {result.junction_id:<8} {result.score!s:>4}  {bar:<{int(MAX_SCORE)}}  "
            f"first: {busiest.movement_id} "
            f"({busiest.measurement.queue_length} waiting, "
            f"{busiest.measurement.longest_wait.total_seconds():.0f}s)"
        )
        lines.extend(
            f"  {'':<8} ALERT {alert.kind} at {alert.movement_id}"
            for alert in application.alerts.list_active(result.junction_id)
        )
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
