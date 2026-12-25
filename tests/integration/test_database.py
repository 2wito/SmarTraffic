"""What both kinds of database promise."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from tests.databases import OpenDatabase, count_rows

from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sql.maintenance import TABLES, delete_everything
from smart_traffic.infrastructure.sqlite.database import SqliteDatabase
from smart_traffic.infrastructure.storage import open_database as open_location

INSERT = """
    INSERT INTO junctions (
        junction_id, name, cycle_us, min_green_us, max_green_us, yellow_us, all_red_us, position
    ) VALUES (?, 'Main', 120, 10, 60, 4, 1, 1)
"""


def test_migrating_twice_keeps_the_data(database: Database) -> None:
    database.execute(INSERT, ("j1",))

    database.migrate()

    assert count_rows(database, "junctions") == 1


def test_transaction_is_undone_when_the_block_raises(database: Database) -> None:
    def insert_and_fail() -> None:
        with database.transaction():
            database.execute(INSERT, ("j1",))
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        insert_and_fail()

    assert count_rows(database, "junctions") == 0


def test_snapshot_does_not_block_a_writer_and_does_not_see_it(
    database: Database, open_database: OpenDatabase
) -> None:
    with closing(open_database()) as reader:
        with reader.read_snapshot():
            assert count_rows(reader, "junctions") == 0

            with database.transaction():
                database.execute(INSERT, ("j1",))

            assert count_rows(reader, "junctions") == 0
        assert count_rows(reader, "junctions") == 1


def test_everything_is_deleted_and_the_schema_stays(database: Database) -> None:
    database.execute(INSERT, ("j1",))

    delete_everything(database)

    assert [count_rows(database, table) for table in TABLES] == [0] * len(TABLES)


def test_many_processes_may_prepare_a_new_database_at_once(open_database: OpenDatabase) -> None:
    with closing(open_database()) as database:
        for table in TABLES:
            database.execute(f"DROP TABLE {table}")
        if isinstance(database, SqliteDatabase):
            database.execute("PRAGMA user_version = 0")
        else:
            database.execute("DROP TABLE schema_versions")

    def prepare(_: int) -> int:
        with closing(open_database()) as database:
            database.migrate()
            return count_rows(database, "junctions")

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(prepare, range(6))) == [0] * 6


def test_file_name_opens_sqlite(tmp_path: Path) -> None:
    with closing(open_location(str(tmp_path / "file.db"))) as database:
        assert isinstance(database, SqliteDatabase)
