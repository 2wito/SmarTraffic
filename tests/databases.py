"""Databases for tests. Every test gets an empty one of its own."""

import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final
from uuid import uuid4

import psycopg
import pytest

from smart_traffic.infrastructure.postgres.database import PostgresDatabase
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sqlite.database import SqliteDatabase

INTEGRITY_ERRORS: Final = (sqlite3.IntegrityError, psycopg.IntegrityError)
POSTGRES_VARIABLE: Final = "SMART_TRAFFIC_TEST_DATABASE_URL"

type OpenDatabase = Callable[[], Database]


@contextmanager
def empty_sqlite(directory: Path) -> Iterator[OpenDatabase]:
    yield lambda: SqliteDatabase(directory / "traffic.db")


@contextmanager
def empty_postgres_url() -> Iterator[str]:
    """Create a schema that only this test sees, and drop it afterwards."""
    url = os.environ.get(POSTGRES_VARIABLE)
    if not url:
        pytest.skip(f"{POSTGRES_VARIABLE} is not set")
    schema = f"test_{uuid4().hex}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}".encode())
        try:
            separator = "&" if "?" in url else "?"
            yield f"{url}{separator}options=-csearch_path%3D{schema}"
        finally:
            admin.execute(f"DROP SCHEMA {schema} CASCADE".encode())


@contextmanager
def empty_postgres() -> Iterator[Callable[[], PostgresDatabase]]:
    with empty_postgres_url() as url:
        yield lambda: PostgresDatabase.connect(url)


def count_rows(database: Database, table: str) -> int:
    row = database.execute(f"SELECT count(*) AS number FROM {table}").fetchone()
    assert row is not None
    return int(row["number"])
