"""Connection to a SQLite file."""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Final

from smart_traffic.infrastructure.sql.database import Result
from smart_traffic.infrastructure.sqlite import schema

LOCK_TIMEOUT_SECONDS: Final = 5.0


class SqliteDatabase:
    """Safe to use beside other processes. Use one per thread."""

    def __init__(self, path: Path) -> None:
        connection = sqlite3.connect(path, timeout=LOCK_TIMEOUT_SECONDS, autocommit=True)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            # WAL lets the dashboard read while events are being written.
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.Error:
            connection.close()
            raise
        self._connection = connection

    def execute(self, statement: str, parameters: Sequence[object] = (), /) -> Result:
        """Run one statement."""
        return self._connection.execute(statement, parameters)

    def execute_many(self, statement: str, rows: Sequence[Sequence[object]], /) -> None:
        """Run one statement for every row of parameters."""
        self._connection.executemany(statement, rows)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Commit everything in the block, or nothing if it raises."""
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._connection.execute("ROLLBACK")
            raise
        self._connection.execute("COMMIT")

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        """Let all queries in the block see the database at the same moment."""
        self._connection.execute("BEGIN")
        try:
            yield
        finally:
            self._connection.execute("ROLLBACK")

    def migrate(self) -> None:
        """Bring the database to the latest schema. Safe to run on every start."""
        with self.transaction():
            schema.migrate(self._connection)

    def claim(self) -> bool:
        """Succeed always: a file is used by one city, on one computer."""
        return True

    def close(self) -> None:
        """Close the connection."""
        self._connection.close()
