"""A clock that keeps telling the real time even if the computer's clock changes."""

import logging
import sys
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Final, Protocol, Self

logger = logging.getLogger(__name__)

# Smaller corrections backwards are absorbed by standing still for a moment.
LARGEST_HIDDEN_CORRECTION: Final = timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class TimeReading:
    """The real time at a known moment of the monotonic counter."""

    utc: datetime
    monotonic_ns: int


class TimeSource(Protocol):
    """A trusted reference for the real time."""

    def read(self) -> TimeReading | None:
        """Return the real time, or ``None`` if it cannot be trusted right now."""
        ...


def read_wall_clock() -> datetime:
    """Return the time shown by the computer, which anyone can change."""
    return datetime.now(UTC)


def read_monotonic_ns() -> int:
    """Return a counter that only moves forward and that nobody can set."""
    if sys.platform == "linux":
        # Unlike the default counter, this one also advances while suspended.
        return time.clock_gettime_ns(time.CLOCK_BOOTTIME)
    return time.monotonic_ns()


class ReliableClock:
    """Tells the real time without depending on the computer's clock.

    The computer's clock is read once, on start. From then on time advances with
    the hardware counter, so changing the clock, the time zone or summer time has
    no effect. The time source corrects a wrong start and slow drift. When it is
    unavailable the clock simply continues, so it is a safeguard and not a
    dependency.

    Safe to use from several threads.
    """

    def __init__(
        self,
        source: TimeSource | None = None,
        *,
        wall_clock: Callable[[], datetime] = read_wall_clock,
        monotonic_ns: Callable[[], int] = read_monotonic_ns,
    ) -> None:
        self._source = source
        self._monotonic_ns = monotonic_ns
        self._lock = threading.Lock()
        self._anchor = TimeReading(wall_clock(), monotonic_ns())
        self._latest = self._anchor.utc
        self.synchronize()

    def now(self) -> datetime:
        """Return the current time in UTC. It does not run backwards."""
        with self._lock:
            self._latest = max(self._latest, self._current())
            return self._latest

    def synchronize(self) -> timedelta | None:
        """Correct the clock and return the correction, or ``None`` if impossible."""
        reading = self._source.read() if self._source is not None else None
        if reading is None:
            if self._source is not None:
                logger.warning("no trusted time source is available, continuing without it")
            return None
        with self._lock:
            before = self._current()
            self._anchor = reading
            correction = self._current() - before
            if correction < -LARGEST_HIDDEN_CORRECTION:
                # Standing still for so long would be worse than one step back.
                self._latest = self._current()
        if abs(correction) > LARGEST_HIDDEN_CORRECTION:
            logger.warning("clock corrected by %.3f seconds", correction.total_seconds())
        return correction

    def _current(self) -> datetime:
        elapsed_ns = self._monotonic_ns() - self._anchor.monotonic_ns
        return self._anchor.utc + timedelta(microseconds=elapsed_ns // 1000)


class PeriodicSynchronizer(AbstractContextManager["PeriodicSynchronizer"]):
    """Synchronises a clock in the background for as long as the block runs."""

    def __init__(self, clock: ReliableClock, interval: timedelta = timedelta(minutes=10)) -> None:
        self._clock = clock
        self._interval_seconds = interval.total_seconds()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="clock-sync", daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stop.set()
        self._thread.join()

    def _run(self) -> None:
        while not self._stop.wait(self._interval_seconds):
            try:
                self._clock.synchronize()
            except Exception:
                logger.exception("clock synchronisation failed, continuing without it")
