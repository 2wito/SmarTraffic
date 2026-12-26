import csv
import io
import zipfile
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random

import pytest

from smart_traffic.__main__ import main
from smart_traffic.domain.identifiers import MovementId
from smart_traffic.recording.comparison import RecordedLights, compare_with_recording
from smart_traffic.recording.recording import (
    InvalidRecordingError,
    RecordedDemand,
    Recording,
    WeeklyDemand,
)
from smart_traffic.recording.scenario import CityWithZurich
from smart_traffic.recording.zurich import EAST, JUNCTION, NORTH, read_archive, rush_days
from smart_traffic.simulator.scenario import ScenarioOptions

COLUMNS = ["time", *(f"d{n}" for n in range(1, 11)), *(f"sg{n}" for n in range(1, 13))]
START = datetime(2019, 1, 7, 5, tzinfo=UTC)
HOUR = 3600
RANDOM = Random(1)

type Row = Mapping[str, object]


def write_archive(path: Path, files: Mapping[str, Mapping[int, Row]]) -> Path:
    """Write rows by second. Everything that is not mentioned is 0."""
    with zipfile.ZipFile(path, "w") as archive:
        for name, rows in files.items():
            text = io.StringIO()
            writer = csv.DictWriter(text, COLUMNS, restval="0.0")
            writer.writeheader()
            for second, row in rows.items():
                time = (START + timedelta(seconds=second)).strftime("%Y-%m-%d %H:%M:%S")
                writer.writerow({"time": time, **row})
            archive.writestr(name, text.getvalue())
    return path


def make_recording(seconds: int = 17 * HOUR) -> Recording:
    """Return a Monday with a vehicle every 20 seconds and a light that alternates."""
    return Recording(
        started_at=START,
        seconds=seconds,
        arrivals={
            NORTH: tuple(range(7, seconds, 60)),
            EAST: tuple(range(3, seconds, 20)),
        },
        greens={
            NORTH: tuple((at, at + 7) for at in range(0, seconds, 48)),
            EAST: tuple((at + 28, at + 42) for at in range(0, seconds, 48)),
        },
        disturbed=((2 * HOUR, 2 * HOUR + 600),),
    )


def test_archive_is_read_in_the_order_of_time(tmp_path: Path) -> None:
    first: dict[int, Row] = {second: {} for second in range(10)}
    first |= {2: {"d4": 1}, 3: {"d4": 1}, 5: {"d4": "1.0", "sg2": 1}, 6: {"sg2": "1.0"}}
    second: dict[int, Row] = {at: {} for at in range(10, 20)}
    second |= {12: {"d5": 1, "sg4": 1}, 15: {"sg11": 1}}

    recording = read_archive(
        write_archive(tmp_path / "a.zip", {"a_late.csv": second, "b_early.csv": first})
    )

    assert (recording.started_at, recording.seconds) == (START, 20)
    assert recording.arrivals == {NORTH: (4, 7), EAST: (17,)}
    assert recording.greens == {NORTH: ((5, 7),), EAST: ((12, 13),)}
    assert recording.disturbed == ((15, 15 + 1 + 90),)


def test_vehicle_that_stands_on_the_detector_at_the_start_is_not_an_arrival(
    tmp_path: Path,
) -> None:
    rows: dict[int, Row] = {0: {"d4": 1}, 1: {}, 2: {"d4": 1}}

    recording = read_archive(write_archive(tmp_path / "a.zip", {"a.csv": rows}))

    assert recording.arrivals[NORTH] == (4,)


def test_flashing_lights_and_missing_time_are_marked_as_disturbed(tmp_path: Path) -> None:
    rows: dict[int, Row] = {0: {}, 1: {"sg1": 8}, 2: {}, 1000: {}, 1001: {}}

    recording = read_archive(write_archive(tmp_path / "a.zip", {"a.csv": rows}))

    assert recording.disturbed == ((1, 999 + 1 + 600),)


@pytest.mark.parametrize(
    "write",
    [
        lambda path: path.write_text("not a zip"),
        lambda path: write_archive(path, {}),
        lambda path: write_archive(path, {"a.csv": {0: {"d4": "x"}}}),
        lambda path: write_archive(path, {"a.csv": {5: {}, 3: {}}}),
        lambda _: None,
    ],
)
def test_wrong_archive_is_refused(tmp_path: Path, write: Callable[[Path], object]) -> None:
    path = tmp_path / "wrong.zip"
    write(path)

    with pytest.raises(InvalidRecordingError):
        read_archive(path)


def test_recording_is_read_back_exactly(tmp_path: Path) -> None:
    make_recording().save(tmp_path / "r.gz")

    assert Recording.load(tmp_path / "r.gz") == make_recording()


@pytest.mark.parametrize("content", [b"", b"text", None])
def test_damaged_recording_is_refused(tmp_path: Path, content: bytes | None) -> None:
    path = tmp_path / "r.gz"
    make_recording().save(path)
    path.write_bytes(path.read_bytes()[:-20] if content is None else content)

    with pytest.raises(InvalidRecordingError):
        Recording.load(path)


def test_recorded_vehicles_arrive_once_and_in_order() -> None:
    demand = RecordedDemand((5, 10, 12), begins_at=6)

    assert demand.next_arrival(timedelta(0), RANDOM) == timedelta(seconds=4)
    assert demand.next_arrival(timedelta(seconds=4), RANDOM) == timedelta(seconds=6)
    assert demand.next_arrival(timedelta(seconds=6), RANDOM) == timedelta.max


def test_weeks_repeat_at_the_same_weekday_and_time() -> None:
    day = 24 * HOUR
    # Recorded from a Wednesday, so the first whole week starts on the next Monday.
    wednesday = datetime(2019, 1, 2, 12, tzinfo=UTC)
    monday = 4 * day + 12 * HOUR
    arrivals = (5, monday + 100, monday + 3 * day, monday + 8 * day)
    friday = datetime(2026, 12, 25, 12, tzinfo=UTC)
    demand = WeeklyDemand(arrivals, wednesday, monday + 9 * day, friday)

    first = demand.next_arrival(timedelta(0), RANDOM)
    second = demand.next_arrival(first, RANDOM)
    third = demand.next_arrival(second, RANDOM)

    assert friday + first == datetime(2026, 12, 28, 0, 1, 40, tzinfo=UTC)
    assert friday + second == datetime(2026, 12, 31, tzinfo=UTC)
    assert friday + third == datetime(2027, 1, 4, 0, 1, 40, tzinfo=UTC)


def test_recording_of_less_than_a_week_has_no_vehicles_to_repeat() -> None:
    demand = WeeklyDemand((5, 10), START, HOUR, START)

    assert demand.next_arrival(timedelta(0), RANDOM) == timedelta.max


def test_only_whole_weekdays_are_compared() -> None:
    days = rush_days(make_recording(seconds=8 * 24 * HOUR))

    assert [day.day for day in days] == [7, 8, 9, 10, 11, 14]
    assert {day.hour for day in days} == {6}


def test_every_kind_of_lights_gets_the_same_vehicles() -> None:
    recording = make_recording()

    results = compare_with_recording(recording, rush_days(recording), timedelta(hours=2))

    # Ten minutes are disturbed, and every minute has one vehicle here and three there.
    assert {result.total.vehicles for result in results.values()} == {110 * 4}
    # They arrive 7, 19, 31 or 43 seconds after a green began, and the next is at 48.
    assert results[RecordedLights.REAL].lanes[NORTH].average == pytest.approx(23, abs=1)
    assert results[RecordedLights.SMART].total.average < 25


def test_disturbed_time_does_not_count() -> None:
    recording = make_recording()
    undisturbed = compare_with_recording(recording, rush_days(recording), timedelta(hours=1))
    broken = Recording(
        recording.started_at,
        recording.seconds,
        recording.arrivals,
        {
            name: tuple(at for at in times if not HOUR + 600 < at[0] < HOUR + 1800)
            for name, times in recording.greens.items()
        },
        ((HOUR + 600, HOUR + 2700),),
    )

    result = compare_with_recording(broken, rush_days(recording), timedelta(hours=1))

    expected = undisturbed[RecordedLights.REAL].total.average
    assert result[RecordedLights.REAL].total.average == pytest.approx(expected, abs=1.5)


def test_recorded_junction_is_simulated_with_real_arrivals() -> None:
    recording = make_recording(seconds=16 * 24 * HOUR)
    city = CityWithZurich(ScenarioOptions(), recording)
    red = {item.junction_id: frozenset[MovementId]() for item in city.junctions()}
    simulation = city.simulate(START)

    events = [event for _ in range(60) for event in simulation.step(red)]

    seconds = [
        (event.occurred_at - START).total_seconds()
        for event in events
        if event.junction_id == JUNCTION.junction_id
    ]
    assert seconds == [3, 7, 23, 43]


def test_commands_convert_and_compare(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    rows: dict[int, Row] = {at: {"d4": at % 60 == 0, "sg2": at % 48 < 7} for at in range(100)}
    rows = {at: {name: int(bool(on)) for name, on in row.items()} for at, row in rows.items()}
    archive, output = write_archive(tmp_path / "a.zip", {"a.csv": rows}), tmp_path / "r.gz"

    assert main(["convert-recording", str(archive), str(output)]) == 0
    assert main(["compare-recording", str(output)]) == 2
    assert "number of days" in capsys.readouterr().err

    make_recording().save(output)
    monkeypatch.setattr(
        "smart_traffic.recording.commands.compare_with_recording",
        lambda recording, days: compare_with_recording(recording, days, timedelta(minutes=5)),
    )
    assert main(["compare-recording", str(output), "--days", "1"]) == 0
    assert "real, as recorded" in capsys.readouterr().out
    assert main(["compare-recording", str(tmp_path / "missing.gz")]) == 2
    assert main(["serve", "--recording", str(archive)]) == 2
