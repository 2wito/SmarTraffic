"""The time of the city, as every service sees it."""

from datetime import datetime

from smart_traffic.application.city import CityState
from smart_traffic.application.ports import Clock


class CityClock:
    """Tells the city time. It stands still between updates and never goes back."""

    def __init__(self, real_clock: Clock, state: CityState) -> None:
        self._real_clock = real_clock
        self._now = state.now(real_clock.now())

    def update(self, state: CityState) -> datetime:
        """Move to the current time and return it."""
        self._now = max(self._now, state.now(self._real_clock.now()))
        return self._now

    def now(self) -> datetime:
        """Return the time of the last update."""
        return self._now
