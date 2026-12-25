"""Amazon SQS, or anything that speaks its protocol.

The queue is of the FIFO kind and every junction is a group of its own: its events stay
in order, and a problem with one junction does not hold up the others.
"""

import hashlib
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.sensor_event import SensorEvent
from smart_traffic.infrastructure.messaging.codec import decode, encode

if TYPE_CHECKING:
    from types_boto3_sqs import SQSClient

logger = logging.getLogger(__name__)

LARGEST_BATCH: Final = 10
"""SQS accepts and returns no more messages at once."""

WAIT_SECONDS: Final = 2


class QueueUnavailableError(Exception):
    """The queue does not answer right now."""


@dataclass(frozen=True, slots=True)
class Message:
    """A delivered message. ``event`` is ``None`` if it cannot be understood."""

    receipt: str
    body: str
    event: SensorEvent | None


def connect() -> "SQSClient":
    """Return a client. Address, region and identity come from the environment."""
    return boto3.client(
        "sqs",
        config=Config(
            connect_timeout=2, read_timeout=WAIT_SECONDS + 5, retries={"total_max_attempts": 2}
        ),
    )


class SqsEventPublisher:
    """Sends events. An event that is sent twice is delivered once."""

    def __init__(self, client: "SQSClient", queue_url: str) -> None:
        self._client = client
        self._queue_url = queue_url

    def publish(self, events: Sequence[SensorEvent]) -> list[SensorEvent]:
        """Send at most ``LARGEST_BATCH`` events and return those to send again."""
        with _explain_failures():
            response = self._client.send_message_batch(
                QueueUrl=self._queue_url,
                Entries=[
                    {
                        "Id": str(index),
                        "MessageBody": encode(event),
                        "MessageGroupId": _digest(event.junction_id),
                        "MessageDeduplicationId": _digest(event.junction_id, event.event_id),
                    }
                    for index, event in enumerate(events)
                ],
            )
        failed = response.get("Failed", [])
        for failure in failed:
            logger.warning("the queue refused an event: %s", failure.get("Message"))
        return [events[int(failure["Id"])] for failure in failed]


class SqsEventConsumer:
    """Receives events and keeps them until they are confirmed."""

    def __init__(
        self, client: "SQSClient", queue_url: str, rejected_queue_url: str | None = None
    ) -> None:
        self._client = client
        self._queue_url = queue_url
        self._rejected_queue_url = rejected_queue_url
        self._held: list[Message] = []

    def receive(self) -> Sequence[Message]:
        """Return the messages that were not confirmed yet, or wait shortly for new ones."""
        if not self._held:
            with _explain_failures():
                response = self._client.receive_message(
                    QueueUrl=self._queue_url,
                    MaxNumberOfMessages=LARGEST_BATCH,
                    WaitTimeSeconds=WAIT_SECONDS,
                )
            self._held = [
                Message(item["ReceiptHandle"], item["Body"], _try_decode(item["Body"]))
                for item in response.get("Messages", [])
            ]
        return self._held

    def reject(self, message: Message) -> None:
        """Put a message aside for a person to look at."""
        logger.error("message that is not a sensor event: %.200r", message.body)
        if self._rejected_queue_url is not None:
            with _explain_failures():
                self._client.send_message(
                    QueueUrl=self._rejected_queue_url,
                    MessageBody=message.body,
                    MessageGroupId="rejected",
                    MessageDeduplicationId=_digest(message.body),
                )

    def confirm(self) -> None:
        """Remove all received messages from the queue."""
        if self._held:
            with _explain_failures():
                # A message that cannot be deleted is delivered again, which does no harm.
                self._client.delete_message_batch(
                    QueueUrl=self._queue_url,
                    Entries=[
                        {"Id": str(index), "ReceiptHandle": message.receipt}
                        for index, message in enumerate(self._held)
                    ],
                )
            self._held = []


@contextmanager
def _explain_failures() -> Iterator[None]:
    try:
        yield
    except (BotoCoreError, ClientError) as error:
        raise QueueUnavailableError(str(error)) from error


def _digest(*parts: str) -> str:
    # SQS allows only some characters in these fields.
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def _try_decode(body: str) -> SensorEvent | None:
    try:
        return decode(body)
    except InvalidValueError:
        return None
