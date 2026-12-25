"""Use case: foresee the vehicles that are on their way from another junction."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from smart_traffic.application.ports import RoadLinkRepository, SensorEventRepository
from smart_traffic.domain.identifiers import JunctionId
from smart_traffic.domain.road_link import RoadLink
from smart_traffic.domain.sensor_event import SensorEventType


@dataclass(frozen=True, slots=True)
class Platoon:
    """Vehicles that passed the previous junction and have not arrived yet.

    Attributes:
        link: The road on which they drive.
        arrivals: Expected arrival time of each vehicle, earliest first.
    """

    link: RoadLink
    arrivals: tuple[datetime, ...]

    @property
    def size(self) -> float:
        """Number of vehicles that are expected to arrive, after some turned off."""
        return len(self.arrivals) * self.link.share


class ArrivalForecast:
    """Derives the platoons from the departures seen at the neighbouring junctions."""

    def __init__(self, links: RoadLinkRepository, events: SensorEventRepository) -> None:
        self._events = events
        self._links: dict[JunctionId, list[RoadLink]] = {}
        for link in links.list_all():
            self._links.setdefault(link.to_junction, []).append(link)

    def platoons(self, junction_id: JunctionId, now: datetime) -> Sequence[Platoon]:
        """Return the platoons on their way to a junction, one per road at most."""
        platoons = [
            Platoon(link, self._expected_arrivals(link, now))
            for link in self._links.get(junction_id, [])
        ]
        return [platoon for platoon in platoons if platoon.arrivals]

    def _expected_arrivals(self, link: RoadLink, now: datetime) -> tuple[datetime, ...]:
        events = self._events.list_between(
            link.from_junction,
            now - link.travel_time,
            now + timedelta(microseconds=1),
            only=SensorEventType.VEHICLE_DEPARTED,
        )
        return tuple(
            event.occurred_at + link.travel_time
            for event in events
            if event.movement_id == link.from_movement
        )
