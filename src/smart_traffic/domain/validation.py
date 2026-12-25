"""Guard functions shared by the domain entities.

Values may come from sensors, files or a database, where type hints are not
enforced. The guards therefore check the type as well as the range.
"""

import math
from datetime import datetime, timedelta
from enum import Enum
from typing import Final

from smart_traffic.domain.errors import InvalidValueError

MAX_TEXT_LENGTH: Final = 100


def require_text(name: str, value: object) -> None:
    """Accept only short, printable text without surrounding whitespace.

    Control characters are refused because they could forge lines in a log.
    """
    if not isinstance(value, str):
        raise InvalidValueError(f"{name} must be text, got {type(value).__name__}")
    if not value or value != value.strip():
        raise InvalidValueError(
            f"{name} must be non-empty without surrounding spaces, got {value[:20]!r}"
        )
    if len(value) > MAX_TEXT_LENGTH:
        raise InvalidValueError(f"{name} must have at most {MAX_TEXT_LENGTH} characters")
    if not value.isprintable():
        raise InvalidValueError(f"{name} must not contain control characters, got {value!r}")


def require_at_least(name: str, value: object, minimum: float) -> None:
    """Accept only finite numbers that are not below ``minimum``."""
    if _finite_number(name, value) < minimum:
        raise InvalidValueError(f"{name} must be >= {minimum}, got {value}")


def require_between(name: str, value: object, minimum: float, maximum: float) -> None:
    """Accept only finite numbers in the range."""
    if not minimum <= _finite_number(name, value) <= maximum:
        raise InvalidValueError(f"{name} must be between {minimum} and {maximum}, got {value}")


def require_positive(name: str, value: object, maximum: float = math.inf) -> None:
    """Accept only finite numbers above zero and not above ``maximum``."""
    if not 0 < _finite_number(name, value) <= maximum:
        raise InvalidValueError(f"{name} must be > 0 and <= {maximum}, got {value}")


def require_whole_number(name: str, value: object, minimum: int, maximum: float = math.inf) -> None:
    """Accept only integers in the range. Half a vehicle does not exist."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidValueError(f"{name} must be a whole number, got {value!r}")
    if not minimum <= value <= maximum:
        raise InvalidValueError(f"{name} must be between {minimum} and {maximum}, got {value}")


def require_member(name: str, value: object, options: type[Enum]) -> None:
    """Accept only members of the enum, and not text that looks like one."""
    if not isinstance(value, options):
        raise InvalidValueError(f"{name} must be a {options.__name__}, got {value!r}")


def require_aware(name: str, value: object) -> None:
    """Accept only times that state their time zone."""
    if not isinstance(value, datetime):
        raise InvalidValueError(f"{name} must be a datetime, got {type(value).__name__}")
    if value.utcoffset() is None:
        raise InvalidValueError(f"{name} must include a time zone")


def require_duration(
    name: str,
    value: object,
    minimum: timedelta = timedelta(0),
    maximum: timedelta = timedelta.max,
) -> None:
    """Accept only durations in the range, which by default excludes negative ones."""
    if not isinstance(value, timedelta):
        raise InvalidValueError(f"{name} must be a duration, got {value!r}")
    if not minimum <= value <= maximum:
        raise InvalidValueError(f"{name} must be between {minimum} and {maximum}, got {value}")


def to_duration(name: str, seconds: object) -> timedelta:
    """Convert seconds, which may have a fraction, to an exact duration."""
    try:
        return timedelta(seconds=_finite_number(name, seconds))
    except OverflowError as error:
        raise InvalidValueError(f"{name} is too long") from error


def _finite_number(name: str, value: object) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool):
        try:
            number = float(value)
        except OverflowError:
            number = math.inf
        if math.isfinite(number):
            return number
    raise InvalidValueError(f"{name} must be a finite number, got {type(value).__name__} value")
