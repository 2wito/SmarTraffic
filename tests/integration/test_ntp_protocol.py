import socket
import struct
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from smart_traffic.infrastructure import ntp
from smart_traffic.infrastructure.ntp import InvalidReplyError, TimeServer, query_server

NOON = datetime(2026, 1, 1, 12, 0, 0, 250_000, tzinfo=UTC)
AFTER_ROLLOVER = datetime(2040, 1, 1, tzinfo=UTC)


def ntp_time(moment: datetime) -> bytes:
    elapsed = moment - datetime(1900, 1, 1, tzinfo=UTC)
    whole = elapsed // timedelta(seconds=1)
    fraction = (elapsed % timedelta(seconds=1)) / timedelta(seconds=1)
    return struct.pack("!II", whole % 2**32, int(fraction * 2**32))


def good_reply(request: bytes, moment: datetime = NOON) -> bytes:
    header = struct.pack("!BBbb", 0x24, 1, 0, -20) + bytes(20)
    return header + request[40:48] + ntp_time(moment) + ntp_time(moment)


@contextmanager
def server(reply_to: Callable[[bytes], bytes]) -> Iterator[TimeServer]:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        listener.bind(("127.0.0.1", 0))

        def serve() -> None:
            request, address = listener.recvfrom(1024)
            listener.sendto(reply_to(request), address)

        thread = threading.Thread(target=serve)
        thread.start()
        yield TimeServer("127.0.0.1", listener.getsockname()[1])
        thread.join()


@pytest.mark.parametrize("moment", [NOON, AFTER_ROLLOVER])
def test_time_is_read_from_a_server(moment: datetime) -> None:
    with server(lambda request: good_reply(request, moment)) as address:
        reading = query_server(address)

    assert abs(reading.utc - moment) < timedelta(seconds=1)


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (lambda reply: reply[:20], "only 20 bytes"),
        (lambda reply: b"\xe4" + reply[1:], "not synchronised"),
        (lambda reply: b"\x23" + reply[1:], "not synchronised"),
        (lambda reply: reply[:1] + b"\0" + reply[2:], "refused"),
        (lambda reply: reply[:24] + bytes(8) + reply[32:], "does not belong"),
        (lambda reply: reply[:40] + ntp_time(NOON - timedelta(seconds=1)), "before it was asked"),
    ],
)
def test_reply_that_cannot_be_trusted_is_refused(
    tamper: Callable[[bytes], bytes], message: str
) -> None:
    with (
        server(lambda request: tamper(good_reply(request))) as address,
        pytest.raises(InvalidReplyError, match=message),
    ):
        query_server(address)


def test_silent_server_does_not_block_forever(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ntp, "TIMEOUT_SECONDS", 0.05)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as silent:
        silent.bind(("127.0.0.1", 0))

        with pytest.raises(OSError, match="timed out"):
            query_server(TimeServer("127.0.0.1", silent.getsockname()[1]))
