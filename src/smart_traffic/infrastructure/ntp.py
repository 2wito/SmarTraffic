"""Real time from several independent internet time servers (SNTP, RFC 4330)."""

import logging
import secrets
import socket
import struct
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from smart_traffic.infrastructure.clock import TimeReading, read_monotonic_ns

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TimeServer:
    """Address of a time server."""

    host: str
    port: int = 123


DEFAULT_SERVERS: Final = (
    TimeServer("time.cloudflare.com"),
    TimeServer("time.google.com"),
    TimeServer("pool.ntp.org"),
)
TIMEOUT_SECONDS: Final = 2.0
LARGEST_DISAGREEMENT: Final = timedelta(milliseconds=500)

PACKET: Final = struct.Struct("!BBbb11I")
CLIENT_REQUEST: Final = 0x23  # version 4, client mode
SERVER_MODE: Final = 4
UNSYNCHRONISED: Final = 3
HIGHEST_STRATUM: Final = 15
NTP_EPOCH: Final = datetime(1900, 1, 1, tzinfo=UTC)
ERA_SECONDS: Final = 2**32
FIRST_ERA_STARTS_AT: Final = 2**31  # smaller values belong to the era from 2036


class InvalidReplyError(Exception):
    """A server sent a reply that must not be trusted."""


def query_server(
    server: TimeServer, monotonic_ns: Callable[[], int] = read_monotonic_ns
) -> TimeReading:
    """Ask one server for the time, compensating for the network delay.

    Raises:
        OSError: The server cannot be reached in time.
        InvalidReplyError: The reply is malformed, forged or unsynchronised.
    """
    # The server repeats this random value, which proves the reply is ours.
    token = (secrets.randbits(32), secrets.randbits(32))
    request = PACKET.pack(CLIENT_REQUEST, 0, 0, 0, *([0] * 9), *token)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
        connection.settimeout(TIMEOUT_SECONDS)
        connection.connect((server.host, server.port))
        sent_ns = monotonic_ns()
        connection.send(request)
        reply = connection.recv(1024)
        received_ns = monotonic_ns()

    received_by_server, sent_by_server = _parse_reply(reply, token)
    round_trip = timedelta(microseconds=(received_ns - sent_ns) // 1000)
    network_delay = max(round_trip - (sent_by_server - received_by_server), timedelta(0))
    return TimeReading(sent_by_server + network_delay / 2, received_ns)


def _parse_reply(reply: bytes, token: tuple[int, int]) -> tuple[datetime, datetime]:
    if len(reply) < PACKET.size:
        raise InvalidReplyError(f"reply has only {len(reply)} bytes")
    flags, stratum, _, _, *words = PACKET.unpack(reply[: PACKET.size])
    if flags & 0b111 != SERVER_MODE or flags >> 6 == UNSYNCHRONISED:
        raise InvalidReplyError("the server is not synchronised")
    if not 1 <= stratum <= HIGHEST_STRATUM:
        raise InvalidReplyError(f"the server refused the request (stratum {stratum})")
    if (words[5], words[6]) != token:
        raise InvalidReplyError("the reply does not belong to the request")
    received, sent = _to_datetime(words[7], words[8]), _to_datetime(words[9], words[10])
    if sent < received:
        raise InvalidReplyError("the server replied before it was asked")
    return received, sent


def _to_datetime(seconds: int, fraction: int) -> datetime:
    if seconds < FIRST_ERA_STARTS_AT:
        seconds += ERA_SECONDS
    return NTP_EPOCH + timedelta(seconds=seconds, microseconds=fraction * 1_000_000 // 2**32)


class NtpTimeSource:
    """Trusts the time only if a majority of independent servers agree on it."""

    def __init__(
        self,
        servers: Sequence[TimeServer] = DEFAULT_SERVERS,
        query: Callable[[TimeServer], TimeReading] = query_server,
    ) -> None:
        self._servers = tuple(servers)
        self._query = query

    def read(self) -> TimeReading | None:
        """Return the agreed time, or ``None`` without a majority."""
        with ThreadPoolExecutor(max_workers=len(self._servers)) as pool:
            replies = [reply for reply in pool.map(self._try_query, self._servers) if reply]
        if not replies:
            return None

        # A server's counter start is comparable even if replies came at other moments.
        def counter_start(reading: TimeReading) -> datetime:
            return reading.utc - timedelta(microseconds=reading.monotonic_ns // 1000)

        ordered = sorted(replies, key=counter_start)
        middle = ordered[len(ordered) // 2]
        agreeing = sum(
            abs(counter_start(reply) - counter_start(middle)) <= LARGEST_DISAGREEMENT
            for reply in ordered
        )
        if agreeing <= len(self._servers) // 2:
            logger.warning("time servers do not agree, ignoring them")
            return None
        return middle

    def _try_query(self, server: TimeServer) -> TimeReading | None:
        try:
            return self._query(server)
        except (OSError, InvalidReplyError) as error:
            logger.info("time server %s failed: %s", server.host, error)
            return None
