"""Database schema and its versioned migrations."""

import sqlite3
from typing import Final

from smart_traffic.infrastructure.sql.database import UnsupportedSchemaError

# Never edit a released migration. Append a new one instead.
MIGRATIONS: Final[tuple[tuple[str, ...], ...]] = (
    (
        """
        CREATE TABLE junctions (
            junction_id       TEXT PRIMARY KEY,
            name              TEXT NOT NULL,
            cycle_seconds     INTEGER NOT NULL,
            min_green_seconds INTEGER NOT NULL,
            max_green_seconds INTEGER NOT NULL,
            yellow_seconds    INTEGER NOT NULL,
            all_red_seconds   INTEGER NOT NULL
        ) STRICT
        """,
        """
        CREATE TABLE movements (
            junction_id         TEXT NOT NULL REFERENCES junctions,
            movement_id         TEXT NOT NULL,
            position            INTEGER NOT NULL,
            direction           TEXT NOT NULL,
            turn                TEXT NOT NULL,
            queue_capacity      INTEGER NOT NULL,
            max_flow_per_minute REAL NOT NULL,
            PRIMARY KEY (junction_id, movement_id)
        ) STRICT
        """,
        """
        CREATE TABLE phases (
            junction_id TEXT NOT NULL REFERENCES junctions,
            phase_id    TEXT NOT NULL,
            position    INTEGER NOT NULL,
            PRIMARY KEY (junction_id, phase_id)
        ) STRICT
        """,
        """
        CREATE TABLE phase_movements (
            junction_id TEXT NOT NULL,
            phase_id    TEXT NOT NULL,
            movement_id TEXT NOT NULL,
            PRIMARY KEY (junction_id, phase_id, movement_id),
            FOREIGN KEY (junction_id, phase_id) REFERENCES phases,
            FOREIGN KEY (junction_id, movement_id) REFERENCES movements
        ) STRICT
        """,
        """
        CREATE TABLE sensor_events (
            sequence       INTEGER PRIMARY KEY,
            junction_id    TEXT NOT NULL,
            event_id       TEXT NOT NULL,
            movement_id    TEXT NOT NULL,
            event_type     TEXT NOT NULL,
            occurred_at_us INTEGER NOT NULL,
            UNIQUE (junction_id, event_id),
            FOREIGN KEY (junction_id, movement_id) REFERENCES movements
        ) STRICT
        """,
        """
        CREATE INDEX sensor_events_by_time
            ON sensor_events (junction_id, occurred_at_us)
        """,
    ),
    (
        """
        CREATE TABLE congestion_snapshots (
            snapshot_id    INTEGER PRIMARY KEY,
            junction_id    TEXT NOT NULL REFERENCES junctions,
            measured_at_us INTEGER NOT NULL,
            load           REAL NOT NULL
        ) STRICT
        """,
        """
        CREATE INDEX congestion_snapshots_by_time
            ON congestion_snapshots (junction_id, measured_at_us)
        """,
        """
        CREATE TABLE movement_snapshots (
            snapshot_id     INTEGER NOT NULL REFERENCES congestion_snapshots,
            position        INTEGER NOT NULL,
            movement_id     TEXT NOT NULL,
            queue_length    INTEGER NOT NULL,
            longest_wait_us INTEGER NOT NULL,
            flow_per_minute REAL NOT NULL,
            load            REAL NOT NULL,
            PRIMARY KEY (snapshot_id, position)
        ) STRICT
        """,
    ),
    (
        """
        CREATE TABLE alerts (
            alert_id       INTEGER PRIMARY KEY,
            junction_id    TEXT NOT NULL,
            movement_id    TEXT NOT NULL,
            kind           TEXT NOT NULL,
            started_at_us  INTEGER NOT NULL,
            detected_at_us INTEGER NOT NULL,
            resolved_at_us INTEGER,
            FOREIGN KEY (junction_id, movement_id) REFERENCES movements
        ) STRICT
        """,
        """
        CREATE UNIQUE INDEX one_active_alert_per_movement
            ON alerts (junction_id, movement_id) WHERE resolved_at_us IS NULL
        """,
    ),
    # Signal timing in whole microseconds, to allow fractions of a second.
    tuple(
        statement
        for name in ("cycle", "min_green", "max_green", "yellow", "all_red")
        for statement in (
            f"ALTER TABLE junctions ADD COLUMN {name}_us INTEGER NOT NULL DEFAULT 0",
            f"UPDATE junctions SET {name}_us = {name}_seconds * 1000000",
            f"ALTER TABLE junctions DROP COLUMN {name}_seconds",
        )
    ),
    (
        """
        CREATE TABLE green_periods (
            green_period_id INTEGER PRIMARY KEY,
            junction_id     TEXT NOT NULL,
            phase_id        TEXT NOT NULL,
            started_at_us   INTEGER NOT NULL,
            ends_at_us      INTEGER NOT NULL,
            mode            TEXT NOT NULL,
            UNIQUE (junction_id, started_at_us),
            FOREIGN KEY (junction_id, phase_id) REFERENCES phases
        ) STRICT
        """,
    ),
    (
        """
        CREATE TABLE road_links (
            road_link_id   INTEGER PRIMARY KEY,
            from_junction  TEXT NOT NULL,
            from_movement  TEXT NOT NULL,
            to_junction    TEXT NOT NULL,
            to_movement    TEXT NOT NULL,
            travel_time_us INTEGER NOT NULL,
            share          REAL NOT NULL,
            UNIQUE (from_junction, from_movement, to_junction, to_movement),
            FOREIGN KEY (from_junction, from_movement) REFERENCES movements,
            FOREIGN KEY (to_junction, to_movement) REFERENCES movements
        ) STRICT
        """,
    ),
    # The order in which junctions were added. PostgreSQL has no rowid.
    (
        "ALTER TABLE junctions ADD COLUMN position INTEGER NOT NULL DEFAULT 0",
        "UPDATE junctions SET position = rowid",
    ),
)


def migrate(connection: sqlite3.Connection) -> None:
    """Bring the database to the latest schema, inside a transaction of the caller."""
    current: int = connection.execute("PRAGMA user_version").fetchone()[0]
    if current > len(MIGRATIONS):
        raise UnsupportedSchemaError(
            f"database schema is version {current}, "
            f"but this application supports up to {len(MIGRATIONS)}"
        )
    for statements in MIGRATIONS[current:]:
        for statement in statements:
            connection.execute(statement)
    connection.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
