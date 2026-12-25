"""Choosing the database."""

from pathlib import Path
from typing import Final

from smart_traffic.infrastructure.postgres.database import PostgresDatabase
from smart_traffic.infrastructure.sql.database import Database
from smart_traffic.infrastructure.sqlite.database import SqliteDatabase

POSTGRES_PREFIXES: Final = ("postgresql://", "postgres://")


def open_database(location: str | Path) -> Database:
    """Open a PostgreSQL address or a SQLite file."""
    if isinstance(location, str) and location.startswith(POSTGRES_PREFIXES):
        return PostgresDatabase(location)
    return SqliteDatabase(Path(location))
