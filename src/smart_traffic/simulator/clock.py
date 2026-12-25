"""A clock controlled by the simulation."""

from datetime import datetime


class SimulatedClock:
    """Shows the simulated time, which may pass faster than the real time."""

    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        """Return the simulated time."""
        return self.current
