"""SQLite storage of the roads between junctions."""

import sqlite3
from collections.abc import Sequence

from smart_traffic.domain.identifiers import JunctionId, MovementId
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.infrastructure.sqlite.time_conversion import MICROSECOND


class SqliteRoadLinkRepository:
    """Stores which movement leads to which junction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def add(self, link: RoadLink) -> None:
        """Store a road. Both of its junctions must exist."""
        self._connection.execute(
            """
            INSERT INTO road_links (
                from_junction, from_movement, to_junction, to_movement, travel_time_us, share
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                link.from_junction,
                link.from_movement,
                link.to_junction,
                link.to_movement,
                link.travel_time // MICROSECOND,
                link.share,
            ),
        )

    def list_all(self) -> Sequence[RoadLink]:
        """Return every road, in the order in which they were added."""
        rows = self._connection.execute("SELECT * FROM road_links ORDER BY road_link_id")
        return [
            RoadLink(
                from_junction=JunctionId(row["from_junction"]),
                from_movement=MovementId(row["from_movement"]),
                to_junction=JunctionId(row["to_junction"]),
                to_movement=MovementId(row["to_movement"]),
                travel_time=row["travel_time_us"] * MICROSECOND,
                share=row["share"],
            )
            for row in rows
        ]
