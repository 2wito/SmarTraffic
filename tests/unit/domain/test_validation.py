import math
from datetime import datetime, timedelta

import pytest

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.movement import Direction
from smart_traffic.domain.validation import (
    require_at_least,
    require_aware,
    require_duration,
    require_member,
    require_positive,
    require_text,
    require_whole_number,
)


@pytest.mark.parametrize("value", ["", " ", "\t\n", " j1", "j1 "])
def test_text_that_is_blank_or_padded_is_rejected(value: str) -> None:
    with pytest.raises(InvalidValueError, match="junction_id"):
        require_text("junction_id", value)


@pytest.mark.parametrize("value", ["j1", "צומת הרצל", "Main St"])
def test_ordinary_text_is_accepted(value: str) -> None:
    require_text("name", value)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, 4.999])
def test_at_least_rejects_low_and_non_finite(value: float) -> None:
    with pytest.raises(InvalidValueError):
        require_at_least("value", value, 5)


def test_at_least_accepts_the_boundary() -> None:
    require_at_least("value", 5, 5)


@pytest.mark.parametrize("value", [math.nan, math.inf, 0, -0.1])
def test_positive_rejects_zero_negative_and_non_finite(value: float) -> None:
    with pytest.raises(InvalidValueError):
        require_positive("value", value)


def test_positive_accepts_a_tiny_number() -> None:
    require_positive("value", 1e-9)


@pytest.mark.parametrize("value", [None, 5, b"j1", "a\nfake log line", "a\0b", "x" * 101])
def test_text_of_wrong_type_length_or_content_is_rejected(value: object) -> None:
    with pytest.raises(InvalidValueError, match="junction_id"):
        require_text("junction_id", value)


def test_longest_text_is_accepted() -> None:
    require_text("name", "x" * 100)


@pytest.mark.parametrize("value", ["5", None, True, 5 + 0j, 10**400])
def test_values_that_are_not_real_numbers_are_rejected(value: object) -> None:
    with pytest.raises(InvalidValueError):
        require_at_least("value", value, 0)
    with pytest.raises(InvalidValueError):
        require_positive("value", value)


@pytest.mark.parametrize("value", [0, 11, 2.5, 2.0, True, "5", None, math.nan, 10**30])
def test_whole_number_rejects_fractions_other_types_and_out_of_range(value: object) -> None:
    with pytest.raises(InvalidValueError):
        require_whole_number("value", value, 1, 10)


@pytest.mark.parametrize("value", [1, 10])
def test_whole_number_accepts_both_limits(value: int) -> None:
    require_whole_number("value", value, 1, 10)


@pytest.mark.parametrize("value", ["north", "up", None])
def test_text_is_not_accepted_in_place_of_an_enum_member(value: object) -> None:
    with pytest.raises(InvalidValueError, match="Direction"):
        require_member("direction", value, Direction)


@pytest.mark.parametrize("value", [datetime(2026, 1, 1), "2026-01-01", 0])  # noqa: DTZ001
def test_time_must_be_a_datetime_with_a_zone(value: object) -> None:
    with pytest.raises(InvalidValueError):
        require_aware("time", value)


@pytest.mark.parametrize("value", [timedelta(microseconds=-1), 5, None])
def test_negative_or_untyped_duration_is_rejected(value: object) -> None:
    with pytest.raises(InvalidValueError):
        require_duration("wait", value)
