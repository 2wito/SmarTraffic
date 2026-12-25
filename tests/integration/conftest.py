from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from tests.databases import OpenDatabase, empty_postgres, empty_sqlite

from smart_traffic.infrastructure.sql.database import Database


@pytest.fixture(params=["sqlite", "postgres"])
def open_database(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[OpenDatabase]:
    """Run the test on each kind of database. The schema is ready."""
    chosen = empty_sqlite(tmp_path) if request.param == "sqlite" else empty_postgres()
    with chosen as open_empty:
        with closing(open_empty()) as database:
            database.migrate()
        yield open_empty


@pytest.fixture
def database(open_database: OpenDatabase) -> Iterator[Database]:
    with closing(open_database()) as database:
        yield database
