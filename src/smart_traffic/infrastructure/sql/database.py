"""What the repositories need from a database."""

from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager
from typing import Any, Protocol


class UnsupportedSchemaError(Exception):
    """The database was created by a newer version of the application."""


class Row(Protocol):
    """One row of a result. Columns are read by name."""

    def __getitem__(self, column: str, /) -> Any:  # noqa: ANN401
        """Return the value of a column."""
        ...


class Result(Protocol):
    """The outcome of a statement."""

    @property
    def rowcount(self) -> int:
        """Return how many rows the statement changed."""
        ...

    def fetchone(self) -> Row | None:
        """Return the next row, or ``None`` after the last."""
        ...

    def __iter__(self) -> Iterator[Row]:
        """Return the remaining rows."""
        ...


class Database(Protocol):
    """A connection to a database. The one who opens it closes it.

    Statements mark their parameters with ``?`` and commit at once, unless they run
    inside ``transaction``.
    """

    def execute(self, statement: str, parameters: Sequence[object] = (), /) -> Result:
        """Run one statement."""
        ...

    def execute_many(self, statement: str, rows: Sequence[Sequence[object]], /) -> None:
        """Run one statement for every row of parameters."""
        ...

    def transaction(self) -> AbstractContextManager[None]:
        """Commit everything in the block, or nothing if it raises."""
        ...

    def read_snapshot(self) -> AbstractContextManager[None]:
        """Let all queries in the block see the database at the same moment."""
        ...

    def migrate(self) -> None:
        """Bring the database to the latest schema. Safe to run on every start."""
        ...

    def claim(self) -> bool:
        """Become the only controller of the city until this connection closes.

        Return ``False`` if another process already is.
        """
        ...

    def close(self) -> None:
        """Close the connection."""
        ...
