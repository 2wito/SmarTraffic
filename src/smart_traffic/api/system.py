"""What the web application expects from the system behind it."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from smart_traffic.application.city import CityPart
from smart_traffic.application.overview import JunctionStatus
from smart_traffic.domain.identifiers import JunctionId, MovementId


class SystemUnavailableError(Exception):
    """The system cannot answer right now. Trying again later may help."""


@dataclass(frozen=True, slots=True)
class LiveSettings:
    """What a person can change while the system runs.

    Attributes:
        speed: How many times faster than real time the simulation runs.
        smart_lights: Whether the lights adapt to the traffic.
        green_wave: Whether they also adapt to vehicles from the previous junction.
            Has an effect only together with smart lights.
    """

    speed: float = 1
    smart_lights: bool = True
    green_wave: bool = True


class TrafficSystem(Protocol):
    """The running system. Every method may be called from several threads.

    Every method may raise ``SystemUnavailableError``.
    """

    def real_now(self) -> datetime:
        """Return the real time."""
        ...

    def simulated_now(self) -> datetime:
        """Return the time in the simulation."""
        ...

    def list_stopped_parts(self) -> Sequence[CityPart]:
        """Return the parts that do not work. Without them the data gets old."""
        ...

    def read_overview(self) -> list[JunctionStatus]:
        """Return the state of all junctions."""
        ...

    def get_settings(self) -> LiveSettings:
        """Return the current settings."""
        ...

    def change_settings(self, settings: LiveSettings) -> None:
        """Replace the settings."""
        ...

    def change_queue(self, junction_id: JunctionId, movement_id: MovementId, change: int) -> int:
        """Add waiting vehicles, or remove them if ``change`` is negative.

        Returns:
            The change that was possible. A full lane takes no more vehicles.

        Raises:
            LookupError: There is no such junction or movement.
        """
        ...
