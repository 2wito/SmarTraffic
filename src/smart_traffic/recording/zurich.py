"""The junction in Zurich whose detectors and lights were published by ETH Zurich.

Data: https://doi.org/10.3929/ethz-b-000556642, described in
https://pmc.ncbi.nlm.nih.gov/articles/PMC10139941/.

Only two of its four roads have a detector that counts cars. The detector on the southern
road sees hardly anything but trams, and the western road has none.
"""

import csv
import io
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.signal import Phase, SignalTiming
from smart_traffic.recording.recording import SECOND, InvalidRecordingError, Recording

NORTH: Final = MovementId("north_straight_or_right")
EAST: Final = MovementId("east_straight_or_right")

DETECTORS: Final = {NORTH: ("d4", 2), EAST: ("d5", 5)}
"""Detector of each movement, and the seconds from there to the stop line."""
LIGHTS: Final = {NORTH: "sg2", EAST: "sg4"}
TRAMS: Final = ("sg11", "sg12")
FLASHING: Final = 8
"""All lights flash yellow, at night or because of a fault. The article omits this value."""
AFTER_TRAM: Final = 90
AFTER_FLASHING: Final = 600
"""Seconds until the queues are normal again."""

# The lights are changed as in the recording: about 48 seconds for a cycle, of which 27
# are lost between the greens, mostly because pedestrians still cross.
JUNCTION: Final = Junction(
    JunctionId("zurich"),
    "צומת אמיתי בציריך",
    [
        Movement(NORTH, Direction.NORTH, Turn.STRAIGHT_OR_RIGHT, 20, 6),
        Movement(EAST, Direction.EAST, Turn.STRAIGHT_OR_RIGHT, 20, 6),
    ],
    [Phase(PhaseId("north"), [NORTH]), Phase(PhaseId("east"), [EAST])],
    SignalTiming.from_seconds(cycle=48, min_green=6, max_green=28, yellow=3, all_red=10.5),
)
USUAL_GREENS: Final = (7 * SECOND, 14 * SECOND)
"""What the real lights gave most often."""


class _Intervals:
    """Collects the periods in which something is on."""

    def __init__(self, extra: int = 0) -> None:
        self._extra = extra
        self.found: list[tuple[int, int]] = []

    def add(self, second: int) -> None:
        end = second + 1 + self._extra
        if self.found and second <= self.found[-1][1]:
            self.found[-1] = (self.found[-1][0], end)
        else:
            self.found.append((second, end))


def read_archive(path: Path) -> Recording:
    """Read the published ZIP file. This takes about a minute."""
    arrivals: dict[MovementId, list[int]] = {movement: [] for movement in DETECTORS}
    greens = {movement: _Intervals() for movement in LIGHTS}
    trams, flashing = _Intervals(AFTER_TRAM), _Intervals(AFTER_FLASHING)
    was_on = dict.fromkeys(DETECTORS, True)
    started_at: datetime | None = None
    second = -1
    try:
        for row in _read_rows(path):
            moment = datetime.fromisoformat(row["time"]).replace(tzinfo=UTC)
            started_at = started_at or moment
            previous, second = second, (moment - started_at) // SECOND
            if second <= previous:
                raise InvalidRecordingError(f"the times are not in order at {moment}")
            for missing in range(previous + 1, second):
                flashing.add(missing)
            for movement, (detector, distance) in DETECTORS.items():
                is_on = float(row[detector]) > 0
                if is_on and not was_on[movement]:
                    arrivals[movement].append(second + distance)
                was_on[movement] = is_on
            for movement, light in LIGHTS.items():
                if float(row[light]) == 1:
                    greens[movement].add(second)
            if any(float(row[light]) == 1 for light in TRAMS):
                trams.add(second)
            if float(row["sg1"]) == FLASHING:
                flashing.add(second)
    except (OSError, zipfile.BadZipFile, KeyError, ValueError) as error:
        raise InvalidRecordingError(f"{path} is not the data set of Zurich: {error}") from error
    if started_at is None:
        raise InvalidRecordingError(f"{path} contains no measurements")
    return Recording(
        started_at=started_at,
        seconds=second + 1,
        arrivals={movement: tuple(at) for movement, at in arrivals.items()},
        greens={movement: tuple(item.found) for movement, item in greens.items()},
        disturbed=_merge([*trams.found, *flashing.found]),
    )


def _read_rows(path: Path) -> Iterator[dict[str, str]]:
    with zipfile.ZipFile(path) as archive:
        parts = []
        for name in archive.namelist():
            if name.endswith(".csv"):
                with archive.open(name) as binary:
                    header, first = binary.readline(), binary.readline()
                if b"time" in header:
                    parts.append((first, name))
        # The files are not named in the order of their dates.
        for _, name in sorted(parts):
            with archive.open(name) as binary:
                yield from csv.DictReader(io.TextIOWrapper(binary, encoding="utf-8"))


def _merge(intervals: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return tuple(merged)


def rush_days(recording: Recording) -> list[datetime]:
    """Return the start of every whole weekday from 6 to 20 o'clock."""
    midnight = recording.started_at.replace(hour=0, minute=0, second=0, microsecond=0)
    end = recording.started_at + recording.seconds * SECOND
    starts = [
        midnight + timedelta(days=day, hours=6) for day in range(recording.seconds // 86400 + 2)
    ]
    return [
        start
        for start in starts
        if start.weekday() < 5  # noqa: PLR2004
        and start >= recording.started_at
        and start + DAY_LENGTH <= end
    ]


DAY_LENGTH: Final = timedelta(hours=14)
