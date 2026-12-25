"""Use case: show the current state of every junction."""

from dataclasses import dataclass

from smart_traffic.application.ports import (
    AlertRepository,
    CongestionRepository,
    JunctionRepository,
)
from smart_traffic.domain.alert import Alert
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.domain.junction import Junction


@dataclass(frozen=True, slots=True)
class JunctionStatus:
    """A junction with its latest measurement, if there is one, and active alerts."""

    junction: Junction
    congestion: JunctionCongestion | None
    alerts: tuple[Alert, ...]


class OverviewService:
    """Reads the results of the analysis without changing anything."""

    def __init__(
        self,
        junctions: JunctionRepository,
        congestion: CongestionRepository,
        alerts: AlertRepository,
    ) -> None:
        self._junctions = junctions
        self._congestion = congestion
        self._alerts = alerts

    def get(self) -> list[JunctionStatus]:
        """Return all junctions, in a fixed order so that they keep their place."""
        return [
            JunctionStatus(
                junction=junction,
                congestion=self._congestion.get_latest(junction.junction_id),
                alerts=tuple(self._alerts.list_active(junction.junction_id)),
            )
            for junction in self._junctions.list_all()
        ]
