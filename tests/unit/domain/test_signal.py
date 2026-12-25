import math
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from tests.builders import timing

from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import MovementId, PhaseId
from smart_traffic.domain.signal import Phase


def test_phase_does_not_follow_later_changes_to_its_input() -> None:
    movement_ids = [MovementId("north")]
    phase = Phase(PhaseId("ns"), movement_ids)

    movement_ids.append(MovementId("east"))

    assert phase.movement_ids == {"north"}


def test_phase_without_movements_is_rejected() -> None:
    with pytest.raises(InvalidValueError, match="at least one movement"):
        Phase(PhaseId("ns"), [])


def test_phase_with_blank_id_is_rejected() -> None:
    with pytest.raises(InvalidValueError, match="phase_id"):
        Phase(PhaseId(" "), [MovementId("north")])


def test_clearance_is_yellow_plus_all_red() -> None:
    assert timing(yellow=3.5, all_red=1.25).clearance == timedelta(seconds=4.75)


def test_lowest_allowed_timing_is_accepted() -> None:
    lowest = timing(1, 1, 1, 3, 1)

    assert lowest.min_green == lowest.max_green


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"cycle": 0}, "cycle"),
        ({"cycle": -90}, "cycle"),
        ({"cycle": 600.001}, "cycle"),
        ({"cycle": 1e300}, "cycle"),
        ({"cycle": math.nan}, "cycle"),
        ({"cycle": "90"}, "cycle"),
        ({"min_green": 0.999}, "min_green"),
        ({"max_green": 9.999}, "max_green"),
        ({"yellow": 2.999}, "yellow"),
        ({"all_red": 0.5}, "all_red"),
    ],
)
def test_unsafe_timing_is_rejected(values: dict[str, Any], field: str) -> None:
    with pytest.raises(InvalidValueError, match=field):
        timing(**values)


def test_plain_number_is_not_accepted_as_a_duration() -> None:
    with pytest.raises(InvalidValueError, match="cycle"):
        replace(timing(), cycle=90)  # type: ignore[arg-type]
