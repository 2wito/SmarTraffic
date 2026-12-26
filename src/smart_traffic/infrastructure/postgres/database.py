"""Connection to a PostgreSQL server."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Final, Self

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from smart_traffic.infrastructure.postgres import schema
from smart_traffic.infrastructure.sql.database import Result

CONNECT_TIMEOUT_SECONDS: Final = 5
# A query that takes this long is stuck, and the lights must not wait for it.
STATEMENT_TIMEOUT: Final = "10s"
# Notice a server that disappeared instead of waiting for it for many minutes.
NETWORK_TIMEOUT_MS: Final = 15_000
MOST_CONNECTIONS: Final = 8

DATABASE_FAILURES: Final = (psycopg.OperationalError, psycopg.InterfaceError)
"""The database is not available right now. Trying again later may help."""


class PostgresDatabase:
    """Use one per thread."""

    def __init__(self, connection: psycopg.Connection[DictRow]) -> None:
        self._connection = connection

    @classmethod
    def connect(cls, url: str) -> Self:
        """Open a connection of its own."""
        connection = psycopg.Connection[DictRow].connect(url, **_OPTIONS)
        try:
            _prepare(connection)
        except psycopg.Error:
            connection.close()
            raise
        return cls(connection)

    def execute(self, statement: str, parameters: Sequence[object] = (), /) -> Result:
        """Run one statement."""
        return self._connection.execute(_translate(statement), parameters)

    def execute_many(self, statement: str, rows: Sequence[Sequence[object]], /) -> None:
        """Run one statement for every row of parameters."""
        with self._connection.cursor() as cursor:
            cursor.executemany(_translate(statement), rows)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Commit everything in the block, or nothing if it raises."""
        with self._connection.transaction():
            yield

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        """Let all queries in the block see the database at the same moment."""
        with self._connection.transaction():
            self._connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            yield

    def migrate(self) -> None:
        """Bring the database to the latest schema. Safe to run on every start."""
        with self._connection.transaction():
            schema.migrate(self._connection)

    def wait_for_turn(self, name: str) -> None:
        """Let others with this name finish their transaction first."""
        self._connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"smart-traffic/{name}",)
        )

    def claim(self, name: str) -> bool:
        """Become the only one with this name until this connection ends.

        Return ``False`` if another connection already is.
        """
        row = self._connection.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS claimed",
            (f"smart-traffic/{name}",),
        ).fetchone()
        return row is not None and row["claimed"] is True

    def close(self) -> None:
        """Close the connection."""
        self._connection.close()


class PostgresPool:
    """Connections that several threads take turns to use."""

    def __init__(self, url: str) -> None:
        self._pool = ConnectionPool(
            url,
            connection_class=psycopg.Connection[DictRow],
            kwargs=_OPTIONS,
            configure=_prepare,
            check=ConnectionPool.check_connection,
            min_size=1,
            max_size=MOST_CONNECTIONS,
            timeout=CONNECT_TIMEOUT_SECONDS,
            open=False,
        )

    def open(self) -> None:
        """Start connecting in the background."""
        self._pool.open()

    @contextmanager
    def database(self) -> Iterator[PostgresDatabase]:
        """Lend a connection for the length of the block."""
        with self._pool.connection() as connection:
            yield PostgresDatabase(connection)

    def close(self) -> None:
        """Close all connections."""
        self._pool.close()


_OPTIONS: Final[dict[str, Any]] = {
    "autocommit": True,
    "row_factory": dict_row,
    "connect_timeout": CONNECT_TIMEOUT_SECONDS,
    "application_name": "smart-traffic",
    "tcp_user_timeout": NETWORK_TIMEOUT_MS,
}


def _prepare(connection: psycopg.Connection[DictRow]) -> None:
    connection.execute("SELECT set_config('statement_timeout', %s, false)", (STATEMENT_TIMEOUT,))


def _translate(statement: str) -> bytes:
    # No statement contains a literal question mark or percent sign.
    return statement.replace("?", "%s").encode()
