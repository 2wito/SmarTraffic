"""Database schema and its versioned migrations.

Times are whole microseconds, as in SQLite: both databases then return exactly what
was stored, in the same way.
"""

from typing import Final, LiteralString

import psycopg
from psycopg.rows import DictRow

from smart_traffic.infrastructure.sql.database import UnsupportedSchemaError

# Any number that no other user of the server locks.
MIGRATION_LOCK: Final = 7_230_145_002

# Never edit a released migration. Append a new one instead.
MIGRATIONS: Final[tuple[tuple[LiteralString, ...], ...]] = (
    (
        """
        CREATE TABLE junctions (
            junction_id  TEXT PRIMARY KEY,
            name         TEXT NOT NULL,
            cycle_us     BIGINT NOT NULL,
            min_green_us BIGINT NOT NULL,
            max_green_us BIGINT NOT NULL,
            yellow_us    BIGINT NOT NULL,
            all_red_us   BIGINT NOT NULL,
            position     INTEGER NOT NULL
        )
        """,
        """
        CREATE TABLE movements (
            junction_id         TEXT NOT NULL REFERENCES junctions,
            movement_id         TEXT NOT NULL,
            position            INTEGER NOT NULL,
            direction           TEXT NOT NULL,
            turn                TEXT NOT NULL,
            queue_capacity      INTEGER NOT NULL,
            max_flow_per_minute DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (junction_id, movement_id)
        )
        """,
        """
        CREATE TABLE phases (
            junction_id TEXT NOT NULL REFERENCES junctions,
            phase_id    TEXT NOT NULL,
            position    INTEGER NOT NULL,
            PRIMARY KEY (junction_id, phase_id)
        )
        """,
        """
        CREATE TABLE phase_movements (
            junction_id TEXT NOT NULL,
            phase_id    TEXT NOT NULL,
            movement_id TEXT NOT NULL,
            PRIMARY KEY (junction_id, phase_id, movement_id),
            FOREIGN KEY (junction_id, phase_id) REFERENCES phases,
            FOREIGN KEY (junction_id, movement_id) REFERENCES movements
        )
        """,
        """
        CREATE TABLE sensor_events (
            sequence       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            junction_id    TEXT NOT NULL,
            event_id       TEXT NOT NULL,
            movement_id    TEXT NOT NULL,
            event_type     TEXT NOT NULL,
            occurred_at_us BIGINT NOT NULL,
            UNIQUE (junction_id, event_id),
            FOREIGN KEY (junction_id, movement_id) REFERENCES movements
        )
        """,
        """
        CREATE INDEX sensor_events_by_time
            ON sensor_events (junction_id, occurred_at_us)
        """,
        """
        CREATE TABLE congestion_snapshots (
            snapshot_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            junction_id    TEXT NOT NULL REFERENCES junctions,
            measured_at_us BIGINT NOT NULL,
            load           DOUBLE PRECISION NOT NULL
        )
        """,
        """
        CREATE INDEX congestion_snapshots_by_time
            ON congestion_snapshots (junction_id, measured_at_us)
        """,
        """
        CREATE TABLE movement_snapshots (
            snapshot_id     BIGINT NOT NULL REFERENCES congestion_snapshots,
            position        INTEGER NOT NULL,
            movement_id     TEXT NOT NULL,
            queue_length    INTEGER NOT NULL,
            longest_wait_us BIGINT NOT NULL,
            flow_per_minute DOUBLE PRECISION NOT NULL,
            load            DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (snapshot_id, position)
        )
        """,
        """
        CREATE TABLE alerts (
            alert_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            junction_id    TEXT NOT NULL,
            movement_id    TEXT NOT NULL,
            kind           TEXT NOT NULL,
            started_at_us  BIGINT NOT NULL,
            detected_at_us BIGINT NOT NULL,
            resolved_at_us BIGINT,
            FOREIGN KEY (junction_id, movement_id) REFERENCES movements
        )
        """,
        """
        CREATE UNIQUE INDEX one_active_alert_per_movement
            ON alerts (junction_id, movement_id) WHERE resolved_at_us IS NULL
        """,
        """
        CREATE TABLE green_periods (
            green_period_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            junction_id     TEXT NOT NULL,
            phase_id        TEXT NOT NULL,
            started_at_us   BIGINT NOT NULL,
            ends_at_us      BIGINT NOT NULL,
            mode            TEXT NOT NULL,
            UNIQUE (junction_id, started_at_us),
            FOREIGN KEY (junction_id, phase_id) REFERENCES phases
        )
        """,
        """
        CREATE TABLE road_links (
            road_link_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            from_junction  TEXT NOT NULL,
            from_movement  TEXT NOT NULL,
            to_junction    TEXT NOT NULL,
            to_movement    TEXT NOT NULL,
            travel_time_us BIGINT NOT NULL,
            share          DOUBLE PRECISION NOT NULL,
            UNIQUE (from_junction, from_movement, to_junction, to_movement),
            FOREIGN KEY (from_junction, from_movement) REFERENCES movements,
            FOREIGN KEY (to_junction, to_movement) REFERENCES movements
        )
        """,
    ),
    # What the separate services share.
    (
        """
        CREATE TABLE city (
            city_id      INTEGER PRIMARY KEY CHECK (city_id = 1),
            real_us      BIGINT NOT NULL,
            simulated_us BIGINT NOT NULL,
            reached_us   BIGINT NOT NULL,
            received_us  BIGINT NOT NULL,
            speed        DOUBLE PRECISION NOT NULL,
            smart_lights BOOLEAN NOT NULL,
            green_wave   BOOLEAN NOT NULL
        )
        """,
        """
        CREATE TABLE queue_changes (
            change_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            junction_id TEXT NOT NULL,
            movement_id TEXT NOT NULL,
            change      INTEGER NOT NULL,
            changed     INTEGER,
            FOREIGN KEY (junction_id, movement_id) REFERENCES movements
        )
        """,
        """
        CREATE TABLE heartbeats (
            part    TEXT PRIMARY KEY,
            seen_at TIMESTAMPTZ NOT NULL
        )
        """,
    ),
)


def migrate(connection: psycopg.Connection[DictRow]) -> None:
    """Bring the database to the latest schema, inside a transaction of the caller."""
    # Several processes may start at the same time.
    connection.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
    connection.execute("CREATE TABLE IF NOT EXISTS schema_versions (version INTEGER PRIMARY KEY)")
    row = connection.execute(
        "SELECT coalesce(max(version), 0) AS version FROM schema_versions"
    ).fetchone()
    current = 0 if row is None else row["version"]
    if current > len(MIGRATIONS):
        raise UnsupportedSchemaError(
            f"database schema is version {current}, "
            f"but this application supports up to {len(MIGRATIONS)}"
        )
    for version, statements in enumerate(MIGRATIONS[current:], start=current + 1):
        for statement in statements:
            connection.execute(statement)
        connection.execute("INSERT INTO schema_versions VALUES (%s)", (version,))
