"""Use case: show the current state of every junction."""

from dataclasses import dataclass

from smart_traffic.application.forecast import ArrivalForecast, Platoon
from smart_traffic.application.ports import (
    AlertRepository,
    Clock,
    CongestionRepository,
    GreenPeriodRepository,
    JunctionRepository,
)
from smart_traffic.domain.alert import Alert
from smart_traffic.domain.congestion import JunctionCongestion
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import GreenPeriod


@dataclass(frozen=True, slots=True)
class JunctionStatus:
    """A junction with everything that is known about it right now.

    ``congestion`` and ``green`` are ``None`` until they exist.
    """

    junction: Junction
    congestion: JunctionCongestion | None
    alerts: tuple[Alert, ...]
    green: GreenPeriod | None
    platoons: tuple[Platoon, ...] = ()


class OverviewService:
    """Reads the results of the analysis without changing anything."""

    def __init__(  # noqa: PLR0913
        self,
        junctions: JunctionRepository,
        congestion: CongestionRepository,
        alerts: AlertRepository,
        greens: GreenPeriodRepository,
        *,
        forecast: ArrivalForecast,
        clock: Clock,
    ) -> None:
        self._junctions = junctions
        self._congestion = congestion
        self._alerts = alerts
        self._greens = greens
        self._forecast = forecast
        self._clock = clock

    def get(self) -> list[JunctionStatus]:
        """Return all junctions, in a fixed order so that they keep their place."""
        now = self._clock.now()
        return [
            JunctionStatus(
                junction=junction,
                congestion=self._congestion.get_latest(junction.junction_id),
                alerts=tuple(self._alerts.list_active(junction.junction_id)),
                green=self._greens.get_latest(junction.junction_id),
                platoons=tuple(self._forecast.platoons(junction.junction_id, now)),
            )
            for junction in self._junctions.list_all()
        ]
