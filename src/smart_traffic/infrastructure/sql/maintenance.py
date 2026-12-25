"""Operations on the database as a whole."""

from typing import Final

from smart_traffic.infrastructure.sql.database import Database

# Tables come before the tables that they refer to.
TABLES: Final = (
    "road_links",
    "green_periods",
    "alerts",
    "movement_snapshots",
    "congestion_snapshots",
    "sensor_events",
    "phase_movements",
    "phases",
    "movements",
    "junctions",
)


def delete_everything(database: Database) -> None:
    """Empty all tables and keep the schema."""
    with database.transaction():
        for table in TABLES:
            database.execute(f"DELETE FROM {table}")
