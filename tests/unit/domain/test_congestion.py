import math
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smart_traffic.domain.congestion import (
    CongestionLevel,
    CongestionScore,
    JunctionCongestion,
    MovementCongestion,
    TrafficMeasurement,
)
from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId

loads = st.floats(min_value=0, allow_nan=False, allow_infinity=False)


@pytest.mark.parametrize(
    ("load", "expected"), [(0.0, 1.0), (0.5, 5.5), (0.76, 7.84), (1.0, 10.0), (3.0, 10.0)]
)
def test_load_is_converted_to_a_score(load: float, expected: float) -> None:
    assert CongestionScore.from_load(load).value == pytest.approx(expected)


@pytest.mark.parametrize("load", [-0.01, math.nan, math.inf])
def test_impossible_load_is_rejected(load: float) -> None:
    with pytest.raises(InvalidValueError, match="load"):
        CongestionScore.from_load(load)


@pytest.mark.parametrize("value", [0.99, 10.01, math.nan])
def test_score_outside_the_scale_is_rejected(value: float) -> None:
    with pytest.raises(InvalidValueError, match="score"):
        CongestionScore(value)


def test_score_is_displayed_with_one_decimal() -> None:
    assert str(CongestionScore.from_load(0.76)) == "7.8"


@given(load=loads)
def test_score_is_always_between_one_and_ten(load: float) -> None:
    assert 1 <= CongestionScore.from_load(load).value <= 10


@given(first=loads, second=loads)
def test_a_heavier_load_never_scores_lower(first: float, second: float) -> None:
    lighter, heavier = sorted((first, second))

    assert CongestionScore.from_load(lighter) <= CongestionScore.from_load(heavier)


@pytest.mark.parametrize("load", [-0.1, math.nan, math.inf])
def test_result_with_an_impossible_load_is_rejected(load: float) -> None:
    measurement = TrafficMeasurement(0, timedelta(0), 0.0)

    with pytest.raises(InvalidValueError, match="load"):
        MovementCongestion(MovementId("m"), measurement, load)
    with pytest.raises(InvalidValueError, match="load"):
        JunctionCongestion(JunctionId("j1"), datetime(2026, 1, 1, tzinfo=UTC), load, ())


def test_result_without_a_time_zone_is_rejected() -> None:
    with pytest.raises(InvalidValueError, match="measured_at"):
        JunctionCongestion(JunctionId("j1"), datetime(2026, 1, 1), 0.0, ())  # noqa: DTZ001


@pytest.mark.parametrize(
    ("score", "level"),
    [
        (1, CongestionLevel.LIGHT),
        (3.94, CongestionLevel.LIGHT),
        (3.96, CongestionLevel.MODERATE),
        (4, CongestionLevel.MODERATE),
        (6.94, CongestionLevel.MODERATE),
        (6.96, CongestionLevel.HEAVY),
        (10, CongestionLevel.HEAVY),
    ],
)
def test_level_agrees_with_the_displayed_score(score: float, level: CongestionLevel) -> None:
    assert CongestionScore(score).level is level
