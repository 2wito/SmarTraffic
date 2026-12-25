from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime

import psycopg
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.databases import count_rows, empty_postgres, empty_postgres_url
from tests.fakes import FakeClock

from smart_traffic.__main__ import DATABASE_VARIABLE, main
from smart_traffic.api.system import LiveSettings
from smart_traffic.infrastructure.clock import TimeReading
from smart_traffic.infrastructure.postgres import schema
from smart_traffic.infrastructure.postgres.database import PostgresDatabase
from smart_traffic.infrastructure.sql.database import UnsupportedSchemaError
from smart_traffic.infrastructure.storage import open_database
from smart_traffic.live import DatabaseInUseError, LiveCity
from smart_traffic.simulator.scenario import ScenarioOptions

type OpenPostgres = Callable[[], PostgresDatabase]


class Offline:
    def read(self) -> TimeReading | None:
        return None


@pytest.fixture
def open_postgres() -> Iterator[OpenPostgres]:
    with empty_postgres() as open_empty:
        yield open_empty


@pytest.fixture
def database(open_postgres: OpenPostgres) -> Iterator[PostgresDatabase]:
    with closing(open_postgres()) as database:
        yield database


def list_tables(database: PostgresDatabase) -> list[str]:
    query = "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
    return [row["tablename"] for row in database.execute(query)]


def test_failed_migration_leaves_no_trace(
    database: PostgresDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        schema, "MIGRATIONS", (("CREATE TABLE half_done (id INTEGER)", "THIS IS NOT SQL"),)
    )

    with pytest.raises(psycopg.errors.SyntaxError):
        database.migrate()

    assert list_tables(database) == []


def test_database_from_a_newer_version_is_refused(database: PostgresDatabase) -> None:
    database.migrate()
    database.execute("INSERT INTO schema_versions VALUES (?)", (len(schema.MIGRATIONS) + 1,))

    with pytest.raises(UnsupportedSchemaError):
        database.migrate()


def test_only_missing_migrations_run(
    database: PostgresDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    database.migrate()
    addition = ("CREATE TABLE added_later (id INTEGER)",)
    monkeypatch.setattr(schema, "MIGRATIONS", (*schema.MIGRATIONS, addition))

    database.migrate()

    assert count_rows(database, "added_later") == 0


def test_second_city_on_the_same_database_is_refused(open_postgres: OpenPostgres) -> None:
    def city() -> LiveCity:
        settings, scenario = LiveSettings(speed=1), ScenarioOptions()
        clock = FakeClock(datetime(2026, 1, 1, 12, tzinfo=UTC))
        return LiveCity(open_postgres, clock, settings=settings, scenario=scenario)

    with city() as first:
        with pytest.raises(DatabaseInUseError), city():
            pytest.fail("two cities would overwrite each other")
        assert len(first.read_overview()) == 3

    with city() as next_city:
        assert next_city.is_running()


def test_snapshot_refuses_to_write(database: PostgresDatabase) -> None:
    database.migrate()

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction), database.read_snapshot():
        database.execute("DELETE FROM junctions")


def test_query_that_is_stuck_is_cancelled(database: PostgresDatabase) -> None:
    database.execute("SET statement_timeout = '50ms'")

    with pytest.raises(psycopg.errors.QueryCanceled):
        database.execute("SELECT pg_sleep(5)")


def test_every_connection_has_a_time_limit(database: PostgresDatabase) -> None:
    row = database.execute("SHOW statement_timeout").fetchone()

    assert row is not None
    assert row["statement_timeout"] == "10s"


def test_server_that_is_down_is_reported() -> None:
    with pytest.raises(psycopg.OperationalError):
        open_database("postgresql://nobody@127.0.0.1:1/none")


def test_server_command_uses_the_database_of_the_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_codes: list[int] = []

    def visit(app: FastAPI, **options: object) -> None:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            assert options["host"] == "0.0.0.0"
            assert len(client.get("/api/status").json()["junctions"]) == 3
        if not exit_codes:
            exit_codes.append(main(["serve"], Offline()))

    monkeypatch.setattr(uvicorn, "run", visit)

    with empty_postgres_url() as url:
        monkeypatch.setenv(DATABASE_VARIABLE, url)
        assert main(["serve", "--host", "0.0.0.0"], Offline()) == 0
    assert exit_codes == [1]
    assert "Another city" in capsys.readouterr().err
