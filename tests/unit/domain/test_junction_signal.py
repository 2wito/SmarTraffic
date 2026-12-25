from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import (
    GreenPeriod,
    JunctionSignal,
    Light,
    SignalMode,
    UnsafeSignalError,
)

START = datetime(2026, 1, 1, 12, tzinfo=UTC)
NORTH_SOUTH = PhaseId("north_south_straight_or_right")
EAST_WEST = PhaseId("east_west_straight_or_right")
ADAPTIVE, EMERGENCY = SignalMode.ADAPTIVE, SignalMode.EMERGENCY


def at(value: float) -> datetime:
    return START + timedelta(seconds=value)


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)


@pytest.fixture
def signal(make_junction: Callable[..., Junction]) -> JunctionSignal:
    """A junction that gave the north and south 20 seconds of green at time 0."""
    signal = JunctionSignal(make_junction())
    signal.start_green(NORTH_SOUTH, seconds(20), ADAPTIVE, at(0))
    return signal


def ends_after(signal: JunctionSignal) -> float:
    assert signal.current is not None
    return (signal.current.ends_at - START).total_seconds()


def test_everybody_sees_red_before_the_first_green(make_junction: Callable[..., Junction]) -> None:
    signal = JunctionSignal(make_junction())

    assert signal.green_movements(START) == frozenset()
    assert signal.is_clear(START)


@pytest.mark.parametrize(
    ("now", "light"),
    [(0, Light.GREEN), (19.9, Light.GREEN), (20, Light.YELLOW), (24, Light.RED), (99, Light.RED)],
)
def test_green_is_followed_by_yellow_and_red(
    signal: JunctionSignal, now: float, light: Light
) -> None:
    assert signal.current is not None
    assert signal.current.light_at(at(now), signal.junction.timing) is light
    assert bool(signal.green_movements(at(now))) is (light is Light.GREEN)


@pytest.mark.parametrize("now", [0, 10, 20, 24, 24.999])
def test_next_phase_cannot_start_before_the_junction_is_clear(
    signal: JunctionSignal, now: float
) -> None:
    with pytest.raises(UnsafeSignalError, match="not cleared"):
        signal.start_green(EAST_WEST, seconds(20), EMERGENCY, at(now))


def test_next_phase_starts_after_the_clearance(signal: JunctionSignal) -> None:
    signal.start_green(EAST_WEST, seconds(20), ADAPTIVE, at(25))

    assert signal.green_movements(at(25)) == {
        "east_straight_or_right",
        "west_straight_or_right",
    }


@pytest.mark.parametrize("duration", [-1, 0, 9.999, 60.001])
def test_green_outside_the_limits_is_refused(signal: JunctionSignal, duration: float) -> None:
    with pytest.raises(UnsafeSignalError, match="outside the limits"):
        signal.start_green(EAST_WEST, seconds(duration), ADAPTIVE, at(30))


def test_unknown_phase_is_refused(signal: JunctionSignal) -> None:
    with pytest.raises(UnsafeSignalError, match="unknown phase"):
        signal.start_green(PhaseId("ghost"), seconds(20), ADAPTIVE, at(30))


@pytest.mark.parametrize(
    ("now", "end"),
    [
        pytest.param(3, 10, id="minimum is kept"),
        pytest.param(15, 15, id="ends at once"),
        pytest.param(22, 20, id="already over"),
    ],
)
def test_shortened_green_keeps_its_minimum(signal: JunctionSignal, now: float, end: float) -> None:
    signal.shorten_green(at(now))

    assert ends_after(signal) == end


@pytest.mark.parametrize(
    ("until", "end"),
    [
        pytest.param(35, 35, id="longer"),
        pytest.param(5, 20, id="never shorter"),
        pytest.param(9999, 120, id="limited to twice the maximum"),
    ],
)
def test_held_green(signal: JunctionSignal, until: float, end: float) -> None:
    signal.hold_green(at(until), EMERGENCY, at(4))

    assert ends_after(signal) == end


def test_light_that_is_not_green_cannot_be_held(signal: JunctionSignal) -> None:
    with pytest.raises(UnsafeSignalError, match="only a green light"):
        signal.hold_green(at(60), EMERGENCY, at(20))


def test_green_continues_when_the_clock_is_set_back(signal: JunctionSignal) -> None:
    signal.follow_clock_set_back(at(-3600))

    assert ends_after(signal) == -3580
    signal.follow_clock_set_back(at(-3590))
    assert ends_after(signal) == -3580


def test_green_of_another_junction_is_refused(signal: JunctionSignal) -> None:
    assert signal.current is not None
    other = replace(signal.current, junction_id=JunctionId("j2"))

    with pytest.raises(InvalidValueError, match="another junction"):
        JunctionSignal(signal.junction, other)


def test_green_must_end_after_it_starts() -> None:
    with pytest.raises(InvalidValueError, match="end after"):
        GreenPeriod(JunctionId("j1"), NORTH_SOUTH, START, START, ADAPTIVE)
