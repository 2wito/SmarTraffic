import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from smart_traffic.infrastructure.sqlite import schema
from smart_traffic.infrastructure.sqlite.connection import open_connection, transaction
from smart_traffic.infrastructure.sqlite.schema import (
    MIGRATIONS,
    UnsupportedSchemaError,
    migrate,
)

INSERT_JUNCTION = "INSERT INTO junctions VALUES (?, 'Main', 120, 10, 60, 4, 1)"
TIMING = "cycle_us, min_green_us, max_green_us, yellow_us, all_red_us"


def count_junctions(connection: sqlite3.Connection) -> int:
    count: int = connection.execute("SELECT count(*) FROM junctions").fetchone()[0]
    return count


def test_migrating_twice_keeps_the_data(connection: sqlite3.Connection) -> None:
    connection.execute(INSERT_JUNCTION, ("j1",))

    migrate(connection)

    assert count_junctions(connection) == 1
    assert connection.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)


def test_database_from_a_newer_version_is_refused(connection: sqlite3.Connection) -> None:
    connection.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")

    with pytest.raises(UnsupportedSchemaError):
        migrate(connection)


def test_failed_migration_leaves_no_trace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broken = (("CREATE TABLE half_done (id INTEGER)", "THIS IS NOT SQL"),)
    monkeypatch.setattr(schema, "MIGRATIONS", broken)

    with closing(open_connection(tmp_path / "new.db")) as connection:
        with pytest.raises(sqlite3.OperationalError):
            migrate(connection)

        assert connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0


def test_transaction_is_undone_when_the_block_raises(connection: sqlite3.Connection) -> None:
    def insert_and_fail() -> None:
        with transaction(connection):
            connection.execute(INSERT_JUNCTION, ("j1",))
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        insert_and_fail()

    assert count_junctions(connection) == 0


def test_reader_and_writer_do_not_block_each_other(
    connection: sqlite3.Connection, database_path: Path
) -> None:
    with closing(open_connection(database_path)) as reader:
        reader.execute("BEGIN")
        assert count_junctions(reader) == 0

        with transaction(connection):
            connection.execute(INSERT_JUNCTION, ("j1",))

        assert count_junctions(reader) == 0
        reader.execute("COMMIT")
        assert count_junctions(reader) == 1


def test_file_that_is_not_a_database_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "notes.db"
    path.write_text("this is not a database " * 100)

    with pytest.raises(sqlite3.DatabaseError):
        open_connection(path)


def test_upgrade_from_the_first_version_keeps_the_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closing(open_connection(tmp_path / "old.db")) as connection:
        with monkeypatch.context() as old_release:
            old_release.setattr(schema, "MIGRATIONS", MIGRATIONS[:1])
            migrate(connection)
        connection.execute(INSERT_JUNCTION, ("j1",))

        migrate(connection)

        assert count_junctions(connection) == 1
        assert connection.execute("SELECT count(*) FROM congestion_snapshots").fetchone()[0] == 0
        timing = connection.execute(f"SELECT {TIMING} FROM junctions").fetchone()
        assert [value / 1_000_000 for value in timing] == [120, 10, 60, 4, 1]
