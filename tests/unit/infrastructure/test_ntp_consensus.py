from datetime import UTC, datetime, timedelta

import pytest

from smart_traffic.infrastructure.clock import TimeReading
from smart_traffic.infrastructure.ntp import InvalidReplyError, NtpTimeSource, TimeServer

NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
A, B, C = TimeServer("a"), TimeServer("b"), TimeServer("c")


def source(**errors: float | Exception) -> NtpTimeSource:
    """Three servers, each with an error in seconds or an exception."""

    def query(server: TimeServer) -> TimeReading:
        error = errors[server.host]
        if isinstance(error, Exception):
            raise error
        # Replies arrive at different moments, which must not count as disagreement.
        delay = {"a": 0, "b": 1, "c": 2}[server.host]
        return TimeReading(NOON + timedelta(seconds=error + delay), delay * 1_000_000_000)

    return NtpTimeSource([A, B, C], query)


def error_of(reading: TimeReading | None) -> float | None:
    if reading is None:
        return None
    elapsed = timedelta(microseconds=reading.monotonic_ns // 1000)
    return (reading.utc - NOON - elapsed).total_seconds()


@pytest.mark.parametrize(
    ("errors", "expected"),
    [
        pytest.param({"a": 0.0, "b": 0.1, "c": 0.2}, 0.1, id="median of all"),
        pytest.param({"a": 9999.0, "b": 0.0, "c": 0.1}, 0.1, id="one lying server"),
        pytest.param({"a": -9999.0, "b": 0.0, "c": 0.1}, 0.0, id="one lying the other way"),
        pytest.param({"a": OSError(), "b": 0.0, "c": 0.1}, 0.1, id="one unreachable"),
        pytest.param({"a": 0.0, "b": 100.0, "c": 200.0}, None, id="all disagree"),
        pytest.param({"a": OSError(), "b": 0.0, "c": 100.0}, None, id="two disagree"),
        pytest.param({"a": 0.0, "b": OSError(), "c": InvalidReplyError()}, None, id="only one"),
        pytest.param({"a": OSError(), "b": OSError(), "c": OSError()}, None, id="offline"),
    ],
)
def test_time_is_trusted_only_with_a_majority(
    errors: dict[str, float | Exception], expected: float | None
) -> None:
    assert error_of(source(**errors).read()) == expected
