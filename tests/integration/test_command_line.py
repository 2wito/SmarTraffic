import re
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from smart_traffic.__main__ import main
from smart_traffic.comparison import Lights
from smart_traffic.infrastructure.clock import TimeReading, read_monotonic_ns
from smart_traffic.infrastructure.sql.time_conversion import from_microseconds
from smart_traffic.infrastructure.sqlite.database import SqliteDatabase


class InternetTime:
    """Internet time that differs from this computer by a known amount."""

    def __init__(self, ahead: timedelta = timedelta(0)) -> None:
        self._ahead = ahead

    def read(self) -> TimeReading | None:
        return TimeReading(datetime.now(UTC) + self._ahead, read_monotonic_ns())


class Offline:
    def read(self) -> TimeReading | None:
        return None


def simulate(*extra: str) -> int:
    return main(["simulate", "--speed", "1000000", *extra], Offline())


def test_simulation_reports_every_minute(capsys: pytest.CaptureFixture[str]) -> None:
    assert simulate("--minutes", "9", "--accident") == 0

    output = capsys.readouterr().out
    assert re.findall(r"^Minute (\d+)$", output, re.MULTILINE) == list("123456789")
    assert output.count("center") == 9
    assert "ALERT possible_incident at east_straight_or_right" in output


def test_saved_simulation_ends_now(tmp_path: Path) -> None:
    path = tmp_path / "run.db"

    assert simulate("--minutes", "2", "--database", str(path)) == 0

    with closing(SqliteDatabase(path)) as database:
        query = "SELECT max(measured_at_us) AS latest FROM congestion_snapshots"
        row = database.execute(query).fetchone()
    assert row is not None
    latest = from_microseconds(row["latest"])
    assert timedelta(0) <= datetime.now(UTC) - latest < timedelta(seconds=30)


def test_existing_file_is_never_touched(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "important.db"
    path.write_text("mine")

    assert simulate("--database", str(path)) == 2
    assert path.read_text() == "mine"
    assert "already exists" in capsys.readouterr().err


def test_missing_folder_is_explained(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert simulate("--database", str(tmp_path / "missing" / "run.db")) == 2
    assert "does not exist" in capsys.readouterr().err


@pytest.mark.parametrize(
    "arguments",
    [
        ["--minutes", "0"],
        ["--minutes", "-5"],
        ["--minutes", "1.5"],
        ["--minutes", "1441"],
        ["--speed", "0"],
        ["--speed", "-1"],
        ["--speed", "nan"],
        ["--speed", "inf"],
        ["--seed", "x"],
        ["--missed-events", "-1"],
        ["--missed-events", "101"],
        ["--missed-events", "nan"],
    ],
)
def test_impossible_options_are_rejected(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        simulate(*arguments)

    assert caught.value.code == 2


def test_stopping_with_ctrl_c_is_not_an_error_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(time, "sleep", interrupt)

    assert simulate() == 130
    assert "Stopped" in capsys.readouterr().out


def test_clock_check_shows_the_difference(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-clock"], InternetTime(ahead=timedelta(seconds=90))) == 0

    match = re.search(r"off by ([+-][\d.]+) seconds", capsys.readouterr().out)
    assert match is not None
    assert float(match[1]) == pytest.approx(-90, abs=1)


def test_clock_check_without_internet(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-clock"], Offline()) == 1
    assert "not available" in capsys.readouterr().out


def test_serve_shows_the_city_only_to_this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    served: dict[str, Any] = {}

    def visit(app: FastAPI, **options: object) -> None:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            served.update(options, status=client.get("/api/status").json())

    monkeypatch.setattr(uvicorn, "run", visit)

    assert (
        main(
            ["serve", "--port", "8123", "--speed", "2", "--fixed-lights", "--no-green-wave"],
            InternetTime(),
        )
        == 0
    )
    assert (served["host"], served["port"]) == ("127.0.0.1", 8123)
    assert served["status"]["settings"] == {
        "speed": 2,
        "smart_lights": False,
        "green_wave": False,
    }
    assert len(served["status"]["junctions"]) == 3


@pytest.mark.parametrize(
    "arguments",
    [
        ["--port", "0"],
        ["--port", "65536"],
        ["--port", "x"],
        ["--speed", "0.5"],
        ["--speed", "10.5"],
    ],
)
def test_impossible_server_options_are_rejected(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["serve", *arguments], Offline())

    assert caught.value.code == 2


def test_comparison_shows_every_kind_of_lights(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["compare", "--minutes", "5", "--runs", "1"], Offline()) == 0

    output = capsys.readouterr().out
    for place in ("all", "center", "station", "park"):
        for lights in ("fixed, equal", "fixed, planned", "smart", r"smart \+ wave"):
            assert re.search(rf"^{place} +{lights} +[\d.]+s +\d+s +\d+$", output, re.MULTILINE)
    shares = re.findall(r"^(?:fixed, \w+|smart|smart \+ wave) +\d+% +[\d.]+s +\d+$", output, re.M)
    assert len(shares) == len(Lights)


@pytest.mark.parametrize("runs", ["0", "-1", "101", "2.5"])
def test_impossible_number_of_runs_is_rejected(runs: str) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["compare", "--runs", runs], Offline())

    assert caught.value.code == 2
