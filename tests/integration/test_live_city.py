import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.fakes import FakeClock

from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.junction import Junction
from smart_traffic.infrastructure.sqlite.alert_repository import SqliteAlertRepository
from smart_traffic.infrastructure.sqlite.connection import open_connection
from smart_traffic.infrastructure.sqlite.junction_repository import SqliteJunctionRepository
from smart_traffic.live import LiveCity
from smart_traffic.simulator.simulation import TrafficSimulation

START = datetime(2026, 1, 1, 12, tzinfo=UTC)


def wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture
def real_clock() -> FakeClock:
    return FakeClock(START)


@pytest.fixture
def city(tmp_path: Path, real_clock: FakeClock) -> LiveCity:
    return LiveCity(tmp_path / "live.db", real_clock, speed=10, seed=1, accident=False)


def test_junctions_are_visible_before_the_first_analysis(city: LiveCity) -> None:
    with city:
        overview = city.read_overview()

    assert [status.junction.junction_id for status in overview] == ["center", "park", "station"]
    assert all(status.congestion is None for status in overview)


def test_city_follows_the_real_clock_at_its_speed(city: LiveCity, real_clock: FakeClock) -> None:
    with city:
        real_clock.current += timedelta(seconds=6.05)
        wait_for(lambda: city.clock.now() == START + timedelta(seconds=60))
        time.sleep(0.05)

        assert city.clock.now() == START + timedelta(seconds=60)
        for status in city.read_overview():
            assert status.congestion is not None
            assert status.congestion.measured_at == START + timedelta(seconds=60)


def test_overview_can_be_read_by_many_threads_while_the_city_runs(
    city: LiveCity, real_clock: FakeClock
) -> None:
    with city, ThreadPoolExecutor(max_workers=8) as pool:
        real_clock.current += timedelta(minutes=1)
        overviews = list(pool.map(lambda _: city.read_overview(), range(100)))

    for overview in overviews:
        times = {status.congestion.measured_at for status in overview if status.congestion}
        assert len(overview) == 3
        assert len(times) <= 2  # junctions are analysed one after the other


def test_overview_shows_one_moment_even_if_data_changes_while_it_is_read(
    city: LiveCity, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_junctions = SqliteJunctionRepository.list_all

    def read_junctions_then_open_an_alert(
        repository: SqliteJunctionRepository,
    ) -> Sequence[Junction]:
        junctions = read_junctions(repository)
        with closing(open_connection(tmp_path / "live.db")) as writer:
            first = junctions[0]
            place = (first.junction_id, first.movements[0].movement_id)
            alert = Alert(*place, AlertKind.LONG_WAIT, START, START)
            SqliteAlertRepository(writer).open(alert)
        return junctions

    with city:
        with monkeypatch.context() as interference:
            interference.setattr(
                SqliteJunctionRepository, "list_all", read_junctions_then_open_an_alert
            )
            during = city.read_overview()
        after = city.read_overview()

    assert not during[0].alerts
    assert len(after[0].alerts) == 1


def test_city_that_crashes_is_reported_as_stopped(
    city: LiveCity, real_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(_: TrafficSimulation) -> None:
        raise RuntimeError("boom")

    with city:
        assert city.is_running()
        monkeypatch.setattr(TrafficSimulation, "step", crash)
        real_clock.current += timedelta(seconds=1)

        wait_for(lambda: not city.is_running())
        assert len(city.read_overview()) == 3


def test_city_stops_when_the_block_ends(city: LiveCity) -> None:
    with city:
        pass

    assert not city.is_running()
