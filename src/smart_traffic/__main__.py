"""Command line: ``python -m smart_traffic``."""

import argparse
import logging
import math
import sys
import time
from collections.abc import Sequence
from contextlib import closing
from datetime import timedelta
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from smart_traffic.api.app import create_app
from smart_traffic.api.schemas import FASTEST_SPEED, SLOWEST_SPEED
from smart_traffic.api.system import LiveSettings
from smart_traffic.application.control import ControlPolicy
from smart_traffic.bootstrap import Application
from smart_traffic.city import build_city
from smart_traffic.comparison import CityResult, Lights, TrafficResult, compare_controls
from smart_traffic.domain.congestion import MAX_SCORE, JunctionCongestion
from smart_traffic.infrastructure.clock import (
    PeriodicSynchronizer,
    ReliableClock,
    TimeSource,
    read_monotonic_ns,
    read_wall_clock,
)
from smart_traffic.infrastructure.ntp import NtpTimeSource
from smart_traffic.infrastructure.sqlite.database import SqliteDatabase
from smart_traffic.live import LiveCity
from smart_traffic.recording import commands as recording_commands
from smart_traffic.recording.recording import InvalidRecordingError
from smart_traffic.roles import commands as role_commands
from smart_traffic.simulator.scenario import Scenario, ScenarioOptions
from smart_traffic.simulator.simulation import STEP

REPORT_INTERVAL = timedelta(minutes=1)
LONGEST_SIMULATION_MINUTES = 24 * 60
MOST_RUNS = 100
HIGHEST_PORT = 65_535
LOCAL_HOST = "127.0.0.1"


def main(arguments: Sequence[str] | None = None, source: TimeSource | None = None) -> int:
    """Run a command and return its exit code."""
    options = _parse(arguments)
    source = source or NtpTimeSource()
    # The report already shows alerts, so only real failures are logged.
    logging.basicConfig(level=logging.ERROR)
    try:
        if options.command in role_commands.NAMES:
            return role_commands.execute(options, source)
        if options.command in recording_commands.NAMES:
            return recording_commands.execute(options)
        own_commands = {
            "check-clock": lambda: _check_clock(source),
            "serve": lambda: _serve(options, source),
            "compare": lambda: _compare(options),
            "simulate": lambda: _simulate(options, source),
        }
        return own_commands[options.command]()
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
    simulate = commands.add_parser("simulate", help="run three example junctions")
    simulate.add_argument("--minutes", type=_minutes, default=20, help="simulated minutes")
    simulate.add_argument("--speed", type=_speed, default=60, help="times faster than real time")
    simulate.add_argument("--database", type=Path, help="new file in which to keep the data")
    compare = commands.add_parser("compare", help="measure how much the adaptive lights help")
    compare.add_argument("--minutes", type=_minutes, default=60, help="simulated minutes")
    compare.add_argument("--runs", type=_runs, default=5, help="repeat with other vehicles")
    connector = role_commands.add_to(commands)
    recording_commands.add_to(commands)
    recording_commands.add_option(serve)
    recording_commands.add_option(connector)
    for command in (serve, simulate, compare, connector):
        command.add_argument("--seed", type=int, default=1, help="same seed, same vehicles")
        command.add_argument("--accident", action="store_true", help="block a road for 9 minutes")
        command.add_argument(
            "--emergency", action="store_true", help="an emergency vehicle every 5 minutes"
        )
        command.add_argument(
            "--missed-events",
            type=_percentage,
            default=0,
            metavar="PERCENT",
            help="share of events that the sensors miss",
        )
    for command in (serve, simulate):
        command.add_argument(
            "--fixed-lights", action="store_true", help="ignore the traffic, for comparison"
        )
        command.add_argument(
            "--no-green-wave", action="store_true", help="every junction decides alone"
        )
    return parser.parse_args(arguments)


def _control_policy(options: argparse.Namespace) -> ControlPolicy:
    return ControlPolicy(
        is_adaptive=not options.fixed_lights, has_green_wave=not options.no_green_wave
    )


def _minutes(text: str) -> int:
    minutes = int(text)
    if not 1 <= minutes <= LONGEST_SIMULATION_MINUTES:
        raise argparse.ArgumentTypeError(f"must be from 1 to {LONGEST_SIMULATION_MINUTES}")
    return minutes


def _runs(text: str) -> int:
    runs = int(text)
    if not 1 <= runs <= MOST_RUNS:
        raise argparse.ArgumentTypeError(f"must be from 1 to {MOST_RUNS}")
    return runs


def _percentage(text: str) -> float:
    percentage = float(text)
    if not 0 <= percentage <= 100:  # noqa: PLR2004
        raise argparse.ArgumentTypeError("must be from 0 to 100")
    return percentage


def _speed(text: str) -> float:
    speed = float(text)
    if not math.isfinite(speed) or speed <= 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return speed


def _live_speed(text: str) -> float:
    speed = _speed(text)
    if not SLOWEST_SPEED <= speed <= FASTEST_SPEED:
        raise argparse.ArgumentTypeError(f"must be from {SLOWEST_SPEED} to {FASTEST_SPEED}")
    return speed


def _port(text: str) -> int:
    port = int(text)
    if not 1 <= port <= HIGHEST_PORT:
        raise argparse.ArgumentTypeError(f"must be from 1 to {HIGHEST_PORT}")
    return port


def _serve(options: argparse.Namespace, source: TimeSource) -> int:
    try:
        scenario = recording_commands.read_scenario(options)
    except InvalidRecordingError as error:
        print(error, file=sys.stderr)
        return 2
    print("Checking the time...", flush=True)
    real_clock = ReliableClock(source)
    with TemporaryDirectory() as directory:
        _serve_city(options, real_clock, Path(directory) / "live.db", scenario)
    return 0


def _serve_city(
    options: argparse.Namespace, real_clock: ReliableClock, database: Path, scenario: Scenario
) -> None:
    with (
        PeriodicSynchronizer(real_clock),
        LiveCity(
            partial(SqliteDatabase, database),
            real_clock,
            settings=LiveSettings(
                speed=options.speed,
                smart_lights=not options.fixed_lights,
                green_wave=not options.no_green_wave,
            ),
            scenario=scenario,
        ) as city,
    ):
        print(f"Open http://{LOCAL_HOST}:{options.port} (Ctrl+C stops)", flush=True)
        # Only this computer can connect: there is no login.
        uvicorn.run(create_app(city), host=LOCAL_HOST, port=options.port, log_level="error")


def _compare(options: argparse.Namespace) -> int:
    print(
        f"Simulating {options.runs} x {options.minutes} minutes with each kind of lights...",
        flush=True,
    )
    duration = timedelta(minutes=options.minutes)
    print(_format_comparison(compare_controls(ScenarioOptions.of(options), duration, options.runs)))
    return 0


def _format_comparison(results: dict[Lights, CityResult]) -> str:
    places: dict[str, dict[Lights, TrafficResult]] = {"all": {}}
    for lights, result in results.items():
        places["all"][lights] = result.total
        for junction_id, item in result.junctions.items():
            places.setdefault(junction_id, {})[lights] = item
    lines = [f"{'Junction':<10}{'Lights':<16}{'Average':>9}{'Longest':>9}{'No room':>9}"]
    for place, by_lights in places.items():
        for lights, item in by_lights.items():
            lines.append(
                f"{place:<10}{lights:<16}"
                f"{item.average_wait.total_seconds():>8.1f}s"
                f"{item.longest_wait.total_seconds():>8.0f}s{item.turned_away:>9}"
            )
    lines += [
        "",
        f"{'Main road, after the first junction':<36}{'Stopped':>9}{'Average':>9}{'Alerts':>9}",
    ]
    for lights, result in results.items():
        road = result.main_road
        vehicles = max(road.vehicles, 1)
        average = road.total_wait.total_seconds() / vehicles
        lines.append(
            f"{lights:<36}{road.stopped / vehicles:>9.0%}{average:>8.1f}s{result.alerts:>9}"
        )
    return "\n".join(lines)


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

    with closing(SqliteDatabase(database)) as connection:
        city = build_city(
            connection, started_at, ScenarioOptions.of(options), _control_policy(options)
        )

        def report(results: list[JunctionCongestion]) -> None:
            elapsed = city.clock.now() - started_at
            if elapsed % REPORT_INTERVAL == timedelta(0):
                print(_format_report(elapsed, results, city.application), flush=True)

        pause_seconds = STEP.total_seconds() / options.speed
        city.runner.run(duration, report, after_step=lambda: time.sleep(pause_seconds))


def _format_report(
    elapsed: timedelta, results: list[JunctionCongestion], application: Application
) -> str:
    lines = [f"Minute {elapsed // timedelta(minutes=1)}"]
    for result in results:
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
