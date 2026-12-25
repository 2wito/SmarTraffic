import math
from collections.abc import Callable
from datetime import timedelta
from random import Random

import pytest
from tests.builders import constant_demand

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.simulator.demand import Demand

MINUTE = timedelta(minutes=1)


def count_arrivals(demand: Demand, start: timedelta, end: timedelta) -> int:
    random = Random(1)
    count, moment = 0, demand.next_arrival(start, random)
    while moment < end:
        count += 1
        moment = demand.next_arrival(moment, random)
    return count


@pytest.mark.parametrize(("minute", "expected"), [(0, 2), (5, 6), (10, 10), (20, 2)])
def test_rate_rises_to_the_peak_and_returns(minute: int, expected: float) -> None:
    assert Demand(2, 10).rate_at(minute * MINUTE) == pytest.approx(expected)


def test_number_of_vehicles_matches_a_constant_rate() -> None:
    arrivals = count_arrivals(constant_demand(10), timedelta(0), 1000 * MINUTE)

    assert arrivals == pytest.approx(10_000, rel=0.03)


def test_changing_rate_brings_the_average_of_quiet_and_peak() -> None:
    arrivals = count_arrivals(Demand(2, 10), timedelta(0), 1000 * MINUTE)

    assert arrivals == pytest.approx(6_000, rel=0.03)


def test_road_without_demand_stays_empty() -> None:
    assert constant_demand(0).next_arrival(timedelta(0), Random(1)) == timedelta.max


@pytest.mark.parametrize(
    "build",
    [
        lambda: constant_demand(-1),
        lambda: Demand(-1, 5),
        lambda: Demand(5, 4),
        lambda: Demand(1, math.inf),
        lambda: Demand(1, 2, period=timedelta(0)),
    ],
)
def test_impossible_demand_is_rejected(build: Callable[[], Demand]) -> None:
    with pytest.raises(InvalidValueError):
        build()
