import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from tests.databases import OpenDatabase, count_rows
from tests.fakes import FakeClock

from smart_traffic.api.system import LiveSettings
from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import SignalMode
from smart_traffic.infrastructure.sql.alert_repository import SqlAlertRepository
from smart_traffic.infrastructure.sql.junction_repository import SqlJunctionRepository
from smart_traffic.live import LiveCity
from smart_traffic.simulator.scenario import ScenarioOptions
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
def city(open_database: OpenDatabase, real_clock: FakeClock) -> LiveCity:
    return LiveCity(
        open_database,
        real_clock,
        settings=LiveSettings(speed=10),
        scenario=ScenarioOptions(),
    )


def test_junctions_are_visible_before_the_first_analysis(city: LiveCity) -> None:
    with city:
        overview = city.read_overview()

    assert [status.junction.junction_id for status in overview] == ["center", "station", "park"]
    assert all(status.congestion is None for status in overview)


def test_city_follows_the_real_clock_at_its_speed(city: LiveCity, real_clock: FakeClock) -> None:
    with city:
        real_clock.current += timedelta(seconds=6.05)
        wait_for(lambda: city.simulated_now() == START + timedelta(seconds=60))
        time.sleep(0.05)

        assert city.simulated_now() == START + timedelta(seconds=60)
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
    city: LiveCity, open_database: OpenDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_junctions = SqlJunctionRepository.list_all

    def read_junctions_then_open_an_alert(
        repository: SqlJunctionRepository,
    ) -> Sequence[Junction]:
        junctions = read_junctions(repository)
        with closing(open_database()) as writer:
            first = junctions[0]
            place = (first.junction_id, first.movements[0].movement_id)
            alert = Alert(*place, AlertKind.LONG_WAIT, START, START)
            SqlAlertRepository(writer).open(alert)
        return junctions

    with city:
        with monkeypatch.context() as interference:
            interference.setattr(
                SqlJunctionRepository, "list_all", read_junctions_then_open_an_alert
            )
            during = city.read_overview()
        after = city.read_overview()

    assert not during[0].alerts
    assert len(after[0].alerts) == 1


def test_city_that_crashes_is_reported_as_stopped(
    city: LiveCity, real_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_: object) -> None:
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


def test_speed_change_does_not_make_the_time_jump(city: LiveCity, real_clock: FakeClock) -> None:
    with city:
        real_clock.current += timedelta(seconds=2)
        wait_for(lambda: city.simulated_now() == START + timedelta(seconds=20))
        city.change_settings(LiveSettings(speed=1))
        real_clock.current += timedelta(seconds=5)
        wait_for(lambda: city.simulated_now() == START + timedelta(seconds=25))
        city.change_settings(LiveSettings(speed=4))
        real_clock.current += timedelta(seconds=5)
        wait_for(lambda: city.simulated_now() == START + timedelta(seconds=45))
        time.sleep(0.05)

        assert city.simulated_now() == START + timedelta(seconds=45)
        assert city.real_now() == START + timedelta(seconds=12)


def test_added_vehicles_are_measured_in_the_next_second(
    city: LiveCity, real_clock: FakeClock
) -> None:
    center, left = JunctionId("center"), MovementId("east_left")

    def measured() -> int | None:
        congestion = city.read_overview()[0].congestion
        lanes = congestion.movements if congestion else ()
        return next((m.measurement.queue_length for m in lanes if m.movement_id == left), None)

    with city:
        assert city.change_queue(center, left, 5) == 5
        assert city.change_queue(center, left, 5) == 3
        real_clock.current += timedelta(seconds=0.1)
        wait_for(lambda: measured() == 8)
        assert city.change_queue(center, left, -20) == -8
        real_clock.current += timedelta(seconds=0.1)
        wait_for(lambda: measured() == 0)


def test_lights_follow_the_smart_lights_switch(city: LiveCity, real_clock: FakeClock) -> None:
    def modes() -> set[SignalMode]:
        return {status.green.mode for status in city.read_overview() if status.green}

    with city:
        city.change_settings(LiveSettings(speed=10, smart_lights=False))
        real_clock.current += timedelta(seconds=30)
        wait_for(lambda: city.simulated_now() == START + timedelta(seconds=300))
        assert modes() == {SignalMode.FIXED}

        city.change_settings(LiveSettings(speed=10, smart_lights=True))
        real_clock.current += timedelta(seconds=30)
        wait_for(lambda: city.simulated_now() == START + timedelta(seconds=600))
        assert SignalMode.FIXED not in modes()


def test_many_people_can_change_things_at_once(city: LiveCity, real_clock: FakeClock) -> None:
    center, left = JunctionId("center"), MovementId("east_left")

    def play(number: int) -> int:
        real_clock.current += timedelta(milliseconds=20)
        city.change_settings(LiveSettings(speed=1 + number % 10, smart_lights=number % 2 == 0))
        city.read_overview()
        return city.change_queue(center, left, 1 if number % 3 else -1)

    with city, ThreadPoolExecutor(max_workers=8) as pool:
        changes = list(pool.map(play, range(200)))
        assert city.is_running()

    assert set(changes) <= {-1, 0, 1}


def test_new_run_starts_a_new_city_in_the_same_database(
    city: LiveCity, open_database: OpenDatabase, real_clock: FakeClock
) -> None:
    with city:
        real_clock.current += timedelta(seconds=6)
        wait_for(lambda: city.simulated_now() == START + timedelta(seconds=60))

    settings, scenario = LiveSettings(speed=10), ScenarioOptions()
    with LiveCity(open_database, real_clock, settings=settings, scenario=scenario) as second:
        overview = second.read_overview()

    assert [status.junction.junction_id for status in overview] == ["center", "station", "park"]
    assert all(status.congestion is None for status in overview)
    with closing(open_database()) as database:
        assert count_rows(database, "sensor_events") == 0
