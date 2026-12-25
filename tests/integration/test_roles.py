"""The services, step by step, with a queue that the test controls."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from tests.databases import count_rows, empty_postgres
from tests.fakes import FakeClock

from smart_traffic.api.system import LiveSettings, SystemUnavailableError
from smart_traffic.application.city import LONGEST_LEAD, CityPart, CityState
from smart_traffic.bootstrap import build_application
from smart_traffic.domain.identifiers import EventId, JunctionId, MovementId
from smart_traffic.domain.sensor_event import SensorEvent, SensorEventType
from smart_traffic.infrastructure.messaging.outbox import Outbox
from smart_traffic.infrastructure.messaging.sqs import Message
from smart_traffic.infrastructure.postgres.city_repository import (
    CityNotPreparedError,
    CityRepository,
    QueueChange,
)
from smart_traffic.infrastructure.postgres.database import DATABASE_FAILURES, PostgresDatabase
from smart_traffic.infrastructure.sql.congestion_repository import SqlCongestionRepository
from smart_traffic.infrastructure.sql.green_period_repository import SqlGreenPeriodRepository
from smart_traffic.infrastructure.sql.sensor_event_repository import SqlSensorEventRepository
from smart_traffic.roles.clock import CityClock
from smart_traffic.roles.connector import ConnectorRole
from smart_traffic.roles.controller import STANDBY_SECONDS, ControllerRole
from smart_traffic.roles.dashboard import RemoteCity
from smart_traffic.roles.ingest import IngestRole
from smart_traffic.simulator.scenario import ScenarioOptions, example_city, example_roads

NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
CENTER, LEFT = JunctionId("center"), MovementId("east_left")
SECOND = timedelta(seconds=1)

type OpenPostgres = Callable[[], PostgresDatabase]


def event(name: str, at: datetime = NOON) -> SensorEvent:
    return SensorEvent(EventId(name), CENTER, LEFT, SensorEventType.VEHICLE_ARRIVED, at)


class FakeConsumer:
    """Holds messages until they are confirmed, like the real one."""

    def __init__(self, *messages: Message) -> None:
        self.held = list(messages)
        self.rejected: list[Message] = []

    def receive(self) -> Sequence[Message]:
        return self.held

    def reject(self, message: Message) -> None:
        self.rejected.append(message)

    def confirm(self) -> None:
        self.held = []


class FakePublisher:
    def __init__(self) -> None:
        self.sent: list[SensorEvent] = []

    def publish(self, events: Sequence[SensorEvent]) -> Sequence[SensorEvent]:
        self.sent += events
        return []


@pytest.fixture
def open_city() -> Iterator[OpenPostgres]:
    with empty_postgres() as open_empty:
        with closing(open_empty()) as database:
            database.migrate()
            application = build_application(database, FakeClock(NOON))
            for simulated in example_city():
                application.junctions.add(simulated.junction)
            for road in example_roads():
                application.roads.add(road)
            CityRepository(database).create(CityState(NOON, NOON, NOON, NOON, speed=1))
        yield open_empty


@pytest.fixture
def database(open_city: OpenPostgres) -> Iterator[PostgresDatabase]:
    with closing(open_city()) as database:
        yield database


@pytest.fixture
def city(database: PostgresDatabase) -> CityRepository:
    return CityRepository(database)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOON)


def test_events_are_confirmed_only_after_they_were_stored(
    open_city: OpenPostgres, clock: FakeClock
) -> None:
    consumer = FakeConsumer(*(Message("", "", event(name)) for name in ("a", "b")))
    failing = open_city()
    role = IngestRole(failing, clock, consumer)
    failing.close()

    with pytest.raises(DATABASE_FAILURES):
        role.advance()
    assert len(consumer.held) == 2

    with closing(open_city()) as database:
        IngestRole(database, clock, consumer).advance()
        assert count_rows(database, "sensor_events") == 2
    assert consumer.held == []


def test_failure_between_storing_and_confirming_keeps_the_messages(
    database: PostgresDatabase, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> bool:
        raise psycopg.OperationalError

    consumer = FakeConsumer(Message("", "", event("a")))
    role = IngestRole(database, clock, consumer)
    monkeypatch.setattr(SqlSensorEventRepository, "add", fail)

    with pytest.raises(psycopg.OperationalError):
        role.advance()

    assert len(consumer.held) == 1


def test_message_that_is_not_an_event_is_put_aside(
    database: PostgresDatabase, clock: FakeClock
) -> None:
    nonsense = Message("", "nonsense", None)
    consumer = FakeConsumer(nonsense, Message("", "", event("a")))

    IngestRole(database, clock, consumer).advance()

    assert consumer.rejected == [nonsense]
    assert consumer.held == []
    assert count_rows(database, "sensor_events") == 1


@pytest.mark.parametrize(("minutes", "stored"), [(14, 1), (16, 0)])
def test_events_may_be_late_after_an_outage(
    database: PostgresDatabase,
    city: CityRepository,
    clock: FakeClock,
    minutes: int,
    stored: int,
) -> None:
    clock.current = NOON + timedelta(minutes=minutes)
    city.report_reached(clock.current)

    IngestRole(database, clock, FakeConsumer(Message("", "", event("a")))).advance()

    assert count_rows(database, "sensor_events") == stored


def test_second_controller_changes_nothing_until_the_first_is_gone(
    open_city: OpenPostgres, database: PostgresDatabase, clock: FakeClock
) -> None:
    first_database = open_city()
    first, second = ControllerRole(first_database, clock), ControllerRole(database, clock)

    assert second.advance() < STANDBY_SECONDS  # it came first
    assert first.advance() == STANDBY_SECONDS
    greens = count_rows(database, "green_periods")
    assert greens == 3
    clock.current += timedelta(hours=1)
    CityRepository(database).report_reached(clock.current)
    assert first.advance() == STANDBY_SECONDS
    assert count_rows(database, "green_periods") == greens

    database.close()
    assert first.advance() < STANDBY_SECONDS
    assert count_rows(first_database, "green_periods") == 2 * greens
    first_database.close()


def test_effect_is_measured_within_two_real_seconds_at_any_speed(
    database: PostgresDatabase, city: CityRepository, clock: FakeClock
) -> None:
    for speed, measured in ((1, 10), (10, 2)):
        now = clock.current
        city.update(lambda _, now=now, speed=speed: CityState(now, now, now, now, speed))  # type: ignore[misc]
        role = ControllerRole(database, clock)
        before = count_rows(database, "congestion_snapshots")
        for _ in range(20):
            role.advance()
            clock.current += SECOND / speed
            city.report_reached(city.read().due(clock.current))
        assert count_rows(database, "congestion_snapshots") - before == 3 * measured
        role._services = None


def test_missing_reports_are_not_mistaken_for_accidents(
    database: PostgresDatabase, city: CityRepository, clock: FakeClock
) -> None:
    IngestRole(database, clock, FakeConsumer(Message("", "", event("a")))).advance()
    controller = ControllerRole(database, clock)
    for _ in range(12):
        clock.current += timedelta(minutes=1)
        city.report_reached(clock.current)
        controller.advance()
    assert count_rows(database, "alerts") == 0

    # Now it is known that nothing else happened: the vehicle really does not move.
    IngestRole(database, clock, FakeConsumer()).advance()
    clock.current += 20 * SECOND
    city.report_reached(clock.current)
    controller.advance()
    assert count_rows(database, "alerts") == 1


def test_old_traffic_is_deleted_and_the_roads_stay(
    database: PostgresDatabase, city: CityRepository, clock: FakeClock
) -> None:
    IngestRole(database, clock, FakeConsumer(Message("", "", event("old")))).advance()
    ControllerRole(database, clock).advance()
    clock.current += timedelta(hours=25)
    city.report_reached(clock.current)
    new = Message("", "", event("new", clock.current))
    IngestRole(database, clock, FakeConsumer(new)).advance()

    ControllerRole(database, clock).advance()

    events = database.execute("SELECT event_id FROM sensor_events")
    assert [row["event_id"] for row in events] == ["new"]
    assert count_rows(database, "congestion_snapshots") == 3
    assert count_rows(database, "movement_snapshots") == 3 * 8
    assert count_rows(database, "road_links") == 4


def test_city_waits_for_its_connector(city: CityRepository, clock: FakeClock) -> None:
    clock.current += timedelta(minutes=5)

    assert city.read().now(clock.now()) == NOON + LONGEST_LEAD


def test_connector_continues_after_a_break_without_a_jump(
    database: PostgresDatabase, city: CityRepository, clock: FakeClock
) -> None:
    clock.current += timedelta(hours=1)
    publisher = FakePublisher()
    with Outbox(publisher) as outbox:
        role = ConnectorRole(database, clock, outbox, ScenarioOptions())
        while role.advance() == 0:
            pass

    assert city.read().reached == NOON + LONGEST_LEAD
    assert all(item.occurred_at < NOON + LONGEST_LEAD for item in publisher.sent)


def test_connector_puts_back_the_vehicles_that_were_measured(
    database: PostgresDatabase, city: CityRepository, clock: FakeClock
) -> None:
    waiting = [Message("", "", event(str(number))) for number in range(5)]
    IngestRole(database, clock, FakeConsumer(*waiting)).advance()
    clock.current += SECOND
    city.report_reached(clock.current)
    ControllerRole(database, clock).advance()
    latest = SqlCongestionRepository(database).get_latest(CENTER)
    assert latest is not None
    assert sum(item.measurement.queue_length for item in latest.movements) == 5

    publisher = FakePublisher()
    with Outbox(publisher) as outbox:
        role = ConnectorRole(database, clock, outbox, ScenarioOptions())
        role.advance()
        assert role._simulation is not None
        assert role._simulation.lanes[CENTER, LEFT].waiting >= 4
    assert len(publisher.sent) < 5


def test_vehicles_drive_only_while_the_stored_light_is_green(
    database: PostgresDatabase, clock: FakeClock
) -> None:
    with Outbox(FakePublisher()) as outbox:
        role = ConnectorRole(database, clock, outbox, ScenarioOptions())
        role.advance()
        assert role._simulation is not None
        assert set(role._read_greens(role._simulation).values()) == {frozenset()}

        ControllerRole(database, clock).advance()

        green = SqlGreenPeriodRepository(database).get_latest(CENTER)
        assert green is not None
        assert green.started_at == role._simulation.now
        moving = role._read_greens(role._simulation)[CENTER]
        assert len(moving) == 2


@pytest.fixture
def remote_city(
    database: PostgresDatabase, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> RemoteCity:
    class Pool:
        def database(self) -> object:
            return nullcontext(database)

    monkeypatch.setattr("smart_traffic.roles.dashboard.ANSWER_SECONDS", 0.2)
    return RemoteCity(Pool(), clock)  # type: ignore[arg-type]


def test_dashboard_shows_every_service_that_is_silent(
    remote_city: RemoteCity, city: CityRepository
) -> None:
    assert remote_city.list_stopped_parts() == list(CityPart)

    city.beat(CityPart.CONNECTOR)
    city.beat(CityPart.INGEST)

    assert remote_city.list_stopped_parts() == [CityPart.CONTROLLER]


def test_change_of_speed_does_not_make_the_time_jump(
    remote_city: RemoteCity, city: CityRepository, clock: FakeClock
) -> None:
    clock.current += 10 * SECOND
    city.report_reached(NOON + 10 * SECOND)

    remote_city.change_settings(LiveSettings(speed=4, smart_lights=False))
    assert remote_city.simulated_now() == NOON + 10 * SECOND
    clock.current += SECOND / 2

    assert remote_city.simulated_now() == NOON + 12 * SECOND
    assert remote_city.get_settings() == LiveSettings(speed=4, smart_lights=False)


def test_queue_change_without_a_connector_is_withdrawn(
    remote_city: RemoteCity, city: CityRepository
) -> None:
    with pytest.raises(SystemUnavailableError):
        remote_city.change_queue(CENTER, LEFT, 3)

    assert city.list_queue_changes() == []


def test_queue_change_is_answered_by_the_connector(
    open_city: OpenPostgres, city: CityRepository, clock: FakeClock
) -> None:
    clock.current += 2 * SECOND
    first = city.request_queue_change(CENTER, LEFT, 20)
    second = city.request_queue_change(CENTER, LEFT, 20)
    withdrawn = city.request_queue_change(CENTER, LEFT, -5)
    publisher = FakePublisher()
    with closing(open_city()) as other, Outbox(publisher) as outbox:
        role = ConnectorRole(other, clock, outbox, ScenarioOptions())
        city.withdraw_queue_change(withdrawn)
        role.advance()
        role.advance()

    assert (city.take_answer(first), city.take_answer(second)) == (8, 0)
    assert city.take_answer(first) is None
    assert sum(item.movement_id == LEFT for item in publisher.sent) >= 8


@pytest.mark.parametrize("place", [("ghost", LEFT), (CENTER, "ghost")])
def test_change_of_an_unknown_lane_is_refused(
    remote_city: RemoteCity, place: tuple[JunctionId, MovementId]
) -> None:
    with pytest.raises(LookupError):
        remote_city.change_queue(*place, 1)


def test_city_that_was_not_prepared_is_reported() -> None:
    with empty_postgres() as open_empty, closing(open_empty()) as database:
        database.migrate()
        with pytest.raises(CityNotPreparedError):
            CityRepository(database).read()


def test_clocks_that_disagree_do_not_turn_back_the_city() -> None:
    state = CityState(NOON, NOON, NOON + timedelta(hours=1), NOON, speed=10)

    assert state.now(NOON - SECOND) == NOON
    assert replace(state, reached=NOON).now(NOON + SECOND) == NOON + LONGEST_LEAD


def test_second_connector_waits_until_the_first_is_gone(
    open_city: OpenPostgres, database: PostgresDatabase, clock: FakeClock
) -> None:
    clock.current += timedelta(minutes=1)
    publisher = FakePublisher()
    with Outbox(publisher) as outbox:
        with closing(open_city()) as first_database:
            ConnectorRole(first_database, clock, outbox, ScenarioOptions()).advance()
            second = ConnectorRole(database, clock, outbox, ScenarioOptions())
            reached = CityRepository(database).read().reached
            assert second.advance() == STANDBY_SECONDS
            assert CityRepository(database).read().reached == reached

        assert second.advance() == 0


def test_change_that_nobody_waits_for_any_more_does_not_happen(
    database: PostgresDatabase,
    city: CityRepository,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    list_changes = CityRepository.list_queue_changes

    def withdraw_in_the_last_moment(repository: CityRepository) -> Sequence[QueueChange]:
        changes = list_changes(repository)
        for change in changes:
            repository.withdraw_queue_change(change.change_id)
        return changes

    monkeypatch.setattr(CityRepository, "list_queue_changes", withdraw_in_the_last_moment)
    city.request_queue_change(CENTER, LEFT, 8)
    clock.current += SECOND
    with Outbox(FakePublisher()) as outbox:
        role = ConnectorRole(database, clock, outbox, ScenarioOptions())
        role.advance()

    assert role._simulation is not None
    assert role._simulation.lanes[CENTER, LEFT].waiting < 8


def test_traffic_is_known_only_until_the_last_stored_event(
    database: PostgresDatabase, city: CityRepository, clock: FakeClock
) -> None:
    clock.current += timedelta(minutes=10)
    city.report_reached(clock.current)
    late = Message("", "", event("late", NOON + timedelta(minutes=3)))
    role = IngestRole(database, clock, FakeConsumer(late))

    role.advance()
    assert city.read().received == NOON + timedelta(minutes=3)

    role.advance()
    assert city.read().received == clock.current


def test_time_of_a_service_never_goes_back(clock: FakeClock) -> None:
    state = CityState(NOON, NOON, NOON + timedelta(hours=1), NOON, speed=1)
    clock.current += 10 * SECOND
    city_clock = CityClock(clock, state)
    clock.current -= 5 * SECOND

    assert city_clock.update(state) == NOON + 10 * SECOND
