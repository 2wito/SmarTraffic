"""Connection to a PostgreSQL server."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Final

import psycopg
from psycopg.rows import DictRow, dict_row

from smart_traffic.infrastructure.postgres import schema
from smart_traffic.infrastructure.sql.database import Result

CONNECT_TIMEOUT_SECONDS: Final = 5
# A query that takes this long is stuck, and the lights must not wait for it.
STATEMENT_TIMEOUT: Final = "10s"
# Any number that no other user of the server locks.
CONTROLLER_LOCK: Final = 7_230_145_001


class PostgresDatabase:
    """Use one per thread."""

    def __init__(self, url: str) -> None:
        self._connection: psycopg.Connection[DictRow] = psycopg.connect(
            url,
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            application_name="smart-traffic",
        )
        try:
            self._connection.execute(
                "SELECT set_config('statement_timeout', %s, false)", (STATEMENT_TIMEOUT,)
            )
        except psycopg.Error:
            self._connection.close()
            raise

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

    def claim(self) -> bool:
        """Take a lock that the server releases when this connection ends."""
        row = self._connection.execute(
            "SELECT pg_try_advisory_lock(%s) AS claimed", (CONTROLLER_LOCK,)
        ).fetchone()
        return row is not None and row["claimed"] is True

    def close(self) -> None:
        """Close the connection."""
        self._connection.close()


def _translate(statement: str) -> bytes:
    # No statement contains a literal question mark or percent sign.
    return statement.replace("?", "%s").encode()
