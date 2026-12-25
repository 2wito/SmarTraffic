"""The ingest: moves sensor events from the queue to the database."""

from collections.abc import Sequence
from typing import Protocol

from smart_traffic.application.city import CityPart
from smart_traffic.application.ports import Clock
from smart_traffic.bootstrap import build_application
from smart_traffic.infrastructure.messaging.sqs import Message
from smart_traffic.infrastructure.postgres.city_repository import CityRepository
from smart_traffic.infrastructure.postgres.database import PostgresDatabase
from smart_traffic.roles.clock import CityClock
from smart_traffic.roles.policies import ANALYSIS_POLICY, INGESTION_POLICY


class Consumer(Protocol):
    """Receives messages and holds them until they are confirmed."""

    def receive(self) -> Sequence[Message]:
        """Return the messages that were not confirmed yet, or wait shortly for new ones."""
        ...

    def reject(self, message: Message) -> None:
        """Put a message aside for a person to look at."""
        ...

    def confirm(self) -> None:
        """Remove all received messages from the queue."""
        ...


class IngestRole:
    """Confirms events only after they were stored. Any number may work side by side.

    ``consumer`` outlives this object, and so do the messages that it holds when the
    database fails.
    """

    def __init__(self, database: PostgresDatabase, clock: Clock, consumer: Consumer) -> None:
        self._city = CityRepository(database)
        self._clock = CityClock(clock, self._city.read())
        self._consumer = consumer
        application = build_application(database, self._clock, INGESTION_POLICY, ANALYSIS_POLICY)
        self._ingestion = application.ingestion

    def advance(self) -> float:
        """Store the next events, or wait shortly for some."""
        messages = self._consumer.receive()
        self._city.beat(CityPart.INGEST)
        now = self._clock.update(self._city.read())
        for message in messages:
            if message.event is None:
                self._consumer.reject(message)
            else:
                self._ingestion.ingest(message.event)
                now = min(now, message.event.occurred_at)
        # Without messages, nothing is on its way.
        self._city.report_received(now)
        self._consumer.confirm()
        return 0
