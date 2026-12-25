from collections.abc import Callable, Iterator
from contextlib import closing

import psycopg
import pytest
from tests.databases import count_rows, empty_postgres

from smart_traffic.infrastructure.postgres import schema
from smart_traffic.infrastructure.postgres.database import PostgresDatabase
from smart_traffic.infrastructure.sql.database import UnsupportedSchemaError

type OpenPostgres = Callable[[], PostgresDatabase]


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
        PostgresDatabase.connect("postgresql://nobody@127.0.0.1:1/none")


def test_only_one_connection_holds_a_name_until_it_closes(open_postgres: OpenPostgres) -> None:
    with closing(open_postgres()) as second:
        with closing(open_postgres()) as first:
            assert first.claim("controller")
            assert not second.claim("controller")
            assert second.claim("connector")

        assert second.claim("controller")
