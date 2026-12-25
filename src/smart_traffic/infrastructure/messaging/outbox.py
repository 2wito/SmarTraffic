"""Sending in the background, so that a slow queue does not stop the sensors."""

import logging
import threading
from collections import deque
from collections.abc import Sequence
from contextlib import AbstractContextManager
from types import TracebackType
from typing import Final, Protocol, Self

from smart_traffic.domain.sensor_event import SensorEvent
from smart_traffic.infrastructure.messaging.sqs import LARGEST_BATCH, QueueUnavailableError

logger = logging.getLogger(__name__)

RETRY_SECONDS: Final = 1.0
FLUSH_SECONDS: Final = 5.0
MOST_WAITING: Final = 100_000


class Publisher(Protocol):
    """Sends a few events."""

    def publish(self, events: Sequence[SensorEvent]) -> Sequence[SensorEvent]:
        """Send the events and return those to send again."""
        ...


class Outbox(AbstractContextManager["Outbox"]):
    """Keeps events until the queue has accepted them.

    When the block ends, it still tries for a few seconds to send what is left.
    """

    def __init__(self, publisher: Publisher, *, retry_seconds: float = RETRY_SECONDS) -> None:
        self._publisher = publisher
        self._retry_seconds = retry_seconds
        self._waiting: deque[SensorEvent] = deque(maxlen=MOST_WAITING)
        self._changed = threading.Condition()
        self._is_closing = False
        self._thread = threading.Thread(target=self._run, name="outbox", daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        with self._changed:
            self._is_closing = True
            self._changed.notify_all()
        self._thread.join(FLUSH_SECONDS)
        if self._waiting:
            logger.error("%d events were not sent", len(self._waiting))

    def put(self, events: Sequence[SensorEvent]) -> None:
        """Send the events as soon as possible."""
        with self._changed:
            self._waiting.extend(events)
            self._changed.notify_all()

    def _run(self) -> None:
        while batch := self._next_batch():
            try:
                remaining = self._publisher.publish(batch)
            except QueueUnavailableError as error:
                logger.warning("events wait because the queue is not available: %s", error)
                remaining = batch
            with self._changed:
                self._waiting.extendleft(reversed(remaining))
                if remaining:
                    self._changed.wait(self._retry_seconds)

    def _next_batch(self) -> list[SensorEvent]:
        """Wait for events and take some. Return nothing when the outbox is closed."""
        with self._changed:
            self._changed.wait_for(lambda: self._waiting or self._is_closing)
            return [self._waiting.popleft() for _ in range(min(LARGEST_BATCH, len(self._waiting)))]
