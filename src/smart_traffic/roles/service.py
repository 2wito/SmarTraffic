"""Keeps a service running while the things it depends on come and go."""

import logging
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Final, Protocol

from smart_traffic.application.city import CityPart
from smart_traffic.infrastructure.messaging.sqs import QueueUnavailableError
from smart_traffic.infrastructure.postgres.database import DATABASE_FAILURES, PostgresDatabase

logger = logging.getLogger(__name__)

RETRY_SECONDS: Final = 1.0
STUCK_AFTER_SECONDS: Final = 60.0


class Role(Protocol):
    """The work of a service, in small steps."""

    def advance(self) -> float:
        """Do what is due and return the seconds until the next step."""
        ...


class LifeSign:
    """A file that shows from outside the process that the service is not stuck."""

    def __init__(self, part: CityPart, directory: Path | None = None) -> None:
        self._path = (directory or Path(tempfile.gettempdir())) / f"smart-traffic-{part}.alive"

    def give(self) -> None:
        """Show that the service is alive now."""
        self._path.touch()

    def is_recent(self) -> bool:
        """Return whether the service was alive a short time ago."""
        try:
            return time.time() - self._path.stat().st_mtime < STUCK_AFTER_SECONDS
        except FileNotFoundError:
            return False


def run_service(
    part: CityPart,
    url: str,
    start: Callable[[PostgresDatabase], Role],
    stop: threading.Event,
    life_sign: LifeSign,
) -> None:
    """Run a role until ``stop`` is set.

    If the database or the queue fails, the role starts again on a new connection. All
    other errors end the process, and whoever started it starts it again.
    """
    while not stop.is_set():
        life_sign.give()
        try:
            with closing(PostgresDatabase.connect(url)) as database:
                role = start(database)
                logger.info("%s started", part)
                while not stop.is_set():
                    pause = role.advance()
                    life_sign.give()
                    stop.wait(pause)
        except (*DATABASE_FAILURES, QueueUnavailableError) as error:
            logger.warning("%s waits: %s", part, str(error).strip())
            stop.wait(RETRY_SECONDS)
