import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from smart_traffic.infrastructure.clock import (
    PeriodicSynchronizer,
    ReliableClock,
    TimeReading,
    TimeSource,
)

NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
SECOND_NS = 1_000_000_000


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)


class Computer:
    """A computer whose clock can be tampered with, unlike its counter."""

    def __init__(self) -> None:
        self.wall = NOON
        self.counter_ns = 500 * SECOND_NS

    def pass_time(self, value: float) -> None:
        self.wall += seconds(value)
        self.counter_ns += round(value * SECOND_NS)

    def clock(self, source: TimeSource | None = None) -> ReliableClock:
        return ReliableClock(
            source, wall_clock=lambda: self.wall, monotonic_ns=lambda: self.counter_ns
        )


class Reference:
    """A time source that reports the computer's start time plus an error."""

    def __init__(self, computer: Computer) -> None:
        self.computer = computer
        self.true_offset: timedelta | None = timedelta(0)

    def read(self) -> TimeReading | None:
        if self.true_offset is None:
            return None
        elapsed = seconds((self.computer.counter_ns - 500 * SECOND_NS) / SECOND_NS)
        return TimeReading(NOON + elapsed + self.true_offset, self.computer.counter_ns)


@pytest.fixture
def computer() -> Computer:
    return Computer()


def test_time_advances_with_fractions_of_a_second(computer: Computer) -> None:
    clock = computer.clock()
    computer.pass_time(1.25)

    assert clock.now() == NOON + seconds(1.25)


@pytest.mark.parametrize("change", [timedelta(hours=-5), timedelta(days=400)])
def test_changing_the_computer_clock_has_no_effect(computer: Computer, change: timedelta) -> None:
    clock = computer.clock()
    computer.wall += change
    computer.pass_time(10)

    assert clock.now() == NOON + seconds(10)


def test_wrong_computer_clock_is_corrected_on_start(computer: Computer) -> None:
    computer.wall -= timedelta(hours=3)

    assert computer.clock(Reference(computer)).now() == NOON


def test_clock_continues_when_the_source_disappears(computer: Computer) -> None:
    reference = Reference(computer)
    clock = computer.clock(reference)
    reference.true_offset = None
    computer.pass_time(3600)

    assert clock.synchronize() is None
    assert clock.now() == NOON + seconds(3600)


def test_slow_drift_is_corrected_forwards(computer: Computer) -> None:
    reference = Reference(computer)
    clock = computer.clock(reference)
    reference.true_offset = seconds(0.3)

    assert clock.synchronize() == seconds(0.3)
    assert clock.now() == NOON + seconds(0.3)


def test_small_correction_backwards_never_turns_time_back(computer: Computer) -> None:
    reference = Reference(computer)
    clock = computer.clock(reference)
    computer.pass_time(10)
    before = clock.now()
    reference.true_offset = seconds(-0.5)
    clock.synchronize()

    assert clock.now() == before
    computer.pass_time(2)
    assert clock.now() == NOON + seconds(11.5)


def test_large_correction_backwards_is_applied_at_once(computer: Computer) -> None:
    reference = Reference(computer)
    clock = computer.clock(reference)
    computer.pass_time(10)
    clock.now()
    reference.true_offset = timedelta(hours=-1)
    clock.synchronize()

    assert clock.now() == NOON + seconds(10) - timedelta(hours=1)


def test_real_clock_agrees_with_the_computer_and_never_runs_backwards() -> None:
    clock = ReliableClock()
    with ThreadPoolExecutor(max_workers=4) as pool:
        series = list(pool.map(lambda _: [clock.now() for _ in range(500)], range(4)))

    assert all(times == sorted(times) for times in series)
    assert abs(clock.now() - datetime.now(UTC)) < seconds(1)


def test_background_synchronisation_survives_errors_and_stops(computer: Computer) -> None:
    class Failing:
        calls = 0
        called_twice = threading.Event()

        def read(self) -> TimeReading | None:
            self.calls += 1
            if self.calls == 1:
                return None
            if self.calls > 2:
                self.called_twice.set()
            raise RuntimeError("unexpected")

    source = Failing()
    with PeriodicSynchronizer(computer.clock(source), seconds(0.001)):
        assert source.called_twice.wait(timeout=5)

    assert not [thread for thread in threading.enumerate() if thread.name == "clock-sync"]
