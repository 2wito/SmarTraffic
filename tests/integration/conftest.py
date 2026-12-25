import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from smart_traffic.infrastructure.sqlite.connection import open_connection
from smart_traffic.infrastructure.sqlite.schema import migrate


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    path = tmp_path / "traffic.db"
    with closing(open_connection(path)) as connection:
        migrate(connection)
    return path


@pytest.fixture
def connection(database_path: Path) -> Iterator[sqlite3.Connection]:
    with closing(open_connection(database_path)) as connection:
        yield connection
