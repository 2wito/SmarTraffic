"""Commands that work with recorded traffic."""

import argparse
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Final

import boto3
from boto3.exceptions import S3TransferFailedError
from botocore.exceptions import BotoCoreError, ClientError

from smart_traffic.recording.comparison import (
    RecordedLights,
    RecordedResult,
    compare_with_recording,
)
from smart_traffic.recording.recording import InvalidRecordingError, Recording
from smart_traffic.recording.scenario import CityWithZurich
from smart_traffic.recording.zurich import read_archive, rush_days
from smart_traffic.simulator.scenario import Scenario, ScenarioOptions

if TYPE_CHECKING:
    from argparse import _SubParsersAction

USUAL_PLACE: Final = Path("data") / "zurich.json.gz"
ADDRESS_VARIABLE: Final = "SMART_TRAFFIC_RECORDING"
"""Where the file is in Amazon S3, such as ``s3://bucket/zurich.json.gz``."""
NAMES: Final = frozenset({"convert-recording", "compare-recording"})


def add_to(commands: "_SubParsersAction[argparse.ArgumentParser]") -> None:
    """Add the commands."""
    convert = commands.add_parser("convert-recording", help="prepare the data set of Zurich")
    convert.add_argument("archive", type=Path, help="the ZIP file from ETH Zurich")
    convert.add_argument("output", type=Path, nargs="?", default=USUAL_PLACE, help="file to write")
    compare = commands.add_parser(
        "compare-recording", help="compare our lights with the real ones in Zurich"
    )
    compare.add_argument(
        "recording", type=Path, nargs="?", default=USUAL_PLACE, help="file from convert-recording"
    )
    compare.add_argument("--days", type=int, default=5, help="number of weekdays")


def add_option(command: argparse.ArgumentParser) -> None:
    """Let a command add the real junction to the example city."""
    command.add_argument(
        "--recording",
        type=Path,
        help=f"file from convert-recording; {USUAL_PLACE} is used if it exists",
    )


def read_scenario(options: argparse.Namespace) -> Scenario:
    """Return the city that the options ask for."""
    city = ScenarioOptions.of(options)
    recording = find_recording(options)
    return city if recording is None else CityWithZurich(city, recording)


def find_recording(options: argparse.Namespace) -> Recording | None:
    """Return the recording that was asked for, or the one in S3 or in the usual place."""
    if options.recording is not None:
        return Recording.load(options.recording)
    address = os.environ.get(ADDRESS_VARIABLE)
    if address:
        return _download(address)
    return Recording.load(USUAL_PLACE) if USUAL_PLACE.exists() else None


def _download(address: str) -> Recording:
    bucket, _, key = address.removeprefix("s3://").partition("/")
    with TemporaryDirectory() as directory:
        path = Path(directory) / "recording.gz"
        try:
            boto3.client("s3").download_file(bucket, key, str(path))
        except (BotoCoreError, ClientError, S3TransferFailedError) as error:
            raise InvalidRecordingError(f"{address} cannot be read: {error}") from error
        return Recording.load(path)


def execute(options: argparse.Namespace) -> int:
    """Run one of the commands and return its exit code."""
    try:
        if options.command == "convert-recording":
            print("Reading the data. This takes a minute or two...", flush=True)
            read_archive(options.archive).save(options.output)
            print(f"Saved {options.output}.")
            return 0
        return _compare(Recording.load(options.recording), options.days)
    except (InvalidRecordingError, OSError) as error:
        print(error, file=sys.stderr)
        return 2


def _compare(recording: Recording, wanted: int) -> int:
    days = rush_days(recording)
    if not 1 <= wanted <= len(days):
        print(f"The number of days must be from 1 to {len(days)}.", file=sys.stderr)
        return 2
    # Spread over the whole recording.
    chosen = [days[index * len(days) // wanted] for index in range(wanted)]
    print(f"Simulating {wanted} days with each kind of lights...", flush=True)
    print(_format(compare_with_recording(recording, chosen)))
    return 0


def _format(results: dict[RecordedLights, RecordedResult]) -> str:
    real = results[RecordedLights.REAL].total.average
    lines = [f"{'Lights':<20}{'North':>8}{'East':>8}{'All':>8}{'Change':>9}"]
    for lights, result in results.items():
        north, east = (lane.average for lane in result.lanes.values())
        average = result.total.average
        change = average / real - 1 if real else 0
        lines.append(f"{lights:<20}{north:>7.1f}s{east:>7.1f}s{average:>7.1f}s{change:>+9.0%}")
    vehicles = results[RecordedLights.REAL].total.vehicles
    lines += ["", f"Average wait of {vehicles} vehicles, outside of trams and faults."]
    return "\n".join(lines)
