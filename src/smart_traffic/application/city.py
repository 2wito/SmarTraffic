"""What the separate services of one city share: its time, settings and parts."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Self

LONGEST_LEAD: Final = timedelta(seconds=3)
"""The city time never runs further ahead of the connector than this."""

LONGEST_GAP: Final = timedelta(minutes=1)
"""Reports that are missing for longer make every queue look stuck."""


class CityPart(StrEnum):
    """A service without which the city does not work fully."""

    CONNECTOR = "connector"
    INGEST = "ingest"
    CONTROLLER = "controller"


@dataclass(frozen=True, slots=True)
class CityState:
    """The time and the settings of the city.

    The time follows the real time at the chosen speed. It waits for the connector: if
    that stops, the city stands still instead of moving on without vehicles.

    Attributes:
        real: A real time at which ``simulated`` was the time in the city.
        simulated: See ``real``.
        reached: Until when the connector has reported what the sensors saw.
        received: Until when these reports have arrived in the database.
        speed: How many times faster than real time the city lives.
        smart_lights: Whether the lights adapt to the traffic.
        green_wave: Whether they also adapt to vehicles from the previous junction.
    """

    real: datetime
    simulated: datetime
    reached: datetime
    received: datetime
    speed: float
    smart_lights: bool = True
    green_wave: bool = True

    def due(self, real: datetime) -> datetime:
        """Return the city time that belongs to a real time."""
        # The computers of two services may disagree by a moment.
        return self.simulated + max(real - self.real, timedelta(0)) * self.speed

    def now(self, real: datetime) -> datetime:
        """Return the time in the city."""
        return min(self.due(real), self.reached + LONGEST_LEAD)

    def is_traffic_known(self, now: datetime) -> bool:
        """Return whether the reports are recent enough to call a waiting vehicle stuck."""
        return now - self.received <= LONGEST_GAP

    def with_settings(
        self, real: datetime, *, speed: float, smart_lights: bool, green_wave: bool
    ) -> Self:
        """Change the settings. The time continues without a jump."""
        return replace(
            self,
            real=real,
            simulated=self.now(real),
            speed=speed,
            smart_lights=smart_lights,
            green_wave=green_wave,
        )

    def resumed(self, real: datetime) -> Self:
        """Continue after a break from where the time stood still."""
        return replace(self, real=real, simulated=self.reached + LONGEST_LEAD)
