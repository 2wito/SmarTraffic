import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from tests.databases import count_rows

from smart_traffic.infrastructure.sql.database import UnsupportedSchemaError
from smart_traffic.infrastructure.sqlite import schema
from smart_traffic.infrastructure.sqlite.database import SqliteDatabase
from smart_traffic.infrastructure.sqlite.schema import MIGRATIONS

INSERT_JUNCTION = "INSERT INTO junctions VALUES (?, 'Main', 120, 10, 60, 4, 1)"
TIMING = ("cycle_us", "min_green_us", "max_green_us", "yellow_us", "all_red_us")


def test_database_from_a_newer_version_is_refused(tmp_path: Path) -> None:
    with closing(SqliteDatabase(tmp_path / "new.db")) as database:
        database.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")

        with pytest.raises(UnsupportedSchemaError):
            database.migrate()


def test_failed_migration_leaves_no_trace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broken = (("CREATE TABLE half_done (id INTEGER)", "THIS IS NOT SQL"),)
    monkeypatch.setattr(schema, "MIGRATIONS", broken)

    with closing(SqliteDatabase(tmp_path / "new.db")) as database:
        with pytest.raises(sqlite3.OperationalError):
            database.migrate()

        assert count_rows(database, "sqlite_master") == 0
        row = database.execute("PRAGMA user_version").fetchone()
        assert row is not None
        assert row["user_version"] == 0


def test_file_that_is_not_a_database_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "notes.db"
    path.write_text("this is not a database " * 100)

    with pytest.raises(sqlite3.DatabaseError):
        SqliteDatabase(path)


def test_upgrade_from_the_first_version_keeps_the_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closing(SqliteDatabase(tmp_path / "old.db")) as database:
        with monkeypatch.context() as old_release:
            old_release.setattr(schema, "MIGRATIONS", MIGRATIONS[:1])
            database.migrate()
        database.execute(INSERT_JUNCTION, ("j1",))

        database.migrate()

        assert count_rows(database, "junctions") == 1
        assert count_rows(database, "congestion_snapshots") == 0
        row = database.execute("SELECT * FROM junctions").fetchone()
        assert row is not None
        assert row["position"] == 1
        assert [row[column] / 1_000_000 for column in TIMING] == [120, 10, 60, 4, 1]
