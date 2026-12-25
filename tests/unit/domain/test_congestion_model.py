import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.builders import timing

from smart_traffic.domain.congestion import JunctionCongestion, TrafficMeasurement
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.domain.errors import InvalidValueError
from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.signal import Phase

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
NORTH = Movement(MovementId("north"), Direction.NORTH, Turn.STRAIGHT_OR_RIGHT, 20, 30.0)
SOUTH = Movement(MovementId("south"), Direction.SOUTH, Turn.STRAIGHT_OR_RIGHT, 20, 30.0)
JUNCTION = Junction(
    JunctionId("j1"),
    "Main",
    [NORTH, SOUTH],
    [Phase(PhaseId("ns"), [NORTH.movement_id, SOUTH.movement_id])],
    timing(40, 10, 60, 4, 1),
)


def measured(queue: int = 0, wait: float = 0, flow: float = 0) -> TrafficMeasurement:
    return TrafficMeasurement(queue, timedelta(seconds=wait), flow)


measurements = st.builds(
    measured, queue=st.integers(0, 1000), wait=st.floats(0, 1e6), flow=st.floats(0, 1e6)
)


def assess(
    north: TrafficMeasurement,
    south: TrafficMeasurement | None = None,
    model: CongestionModel | None = None,
) -> JunctionCongestion:
    by_movement = {NORTH.movement_id: north, SOUTH.movement_id: south or measured()}
    return (model or CongestionModel()).assess(JUNCTION, by_movement, NOW)


def test_documented_example_scores_7_8() -> None:
    north = assess(measured(queue=18, wait=84, flow=15)).movements[0]

    assert north.load == pytest.approx(0.76)
    assert str(north.score) == "7.8"


def test_empty_junction_scores_one() -> None:
    result = assess(measured())

    assert result.score.value == 1
    assert (result.junction_id, result.measured_at) == ("j1", NOW)


def test_demand_far_above_capacity_scores_ten() -> None:
    overloaded = measured(queue=500, wait=9999, flow=999)

    assert assess(overloaded, overloaded).score.value == pytest.approx(10)


@pytest.mark.parametrize(
    ("measurement", "expected"),
    [
        (measured(queue=100), 0.5),
        (measured(wait=1000), 0.3),
        (measured(flow=1000), 0.2),
    ],
)
def test_one_extreme_value_cannot_exceed_its_own_weight(
    measurement: TrafficMeasurement, expected: float
) -> None:
    assert assess(measurement).movements[0].load == pytest.approx(expected)


def test_blocked_movement_is_not_hidden_by_an_empty_one() -> None:
    blocked = measured(queue=20, wait=120, flow=30)

    assert assess(blocked).load == pytest.approx(0.7 * 1 + 0.3 * 0.5)


def test_priority_goes_to_the_highest_load_then_to_the_longest_wait() -> None:
    busier = assess(measured(queue=1), measured(queue=10))
    ignoring_wait = CongestionModel(queue_weight=1, wait_weight=0, flow_weight=0)
    same_load = assess(measured(queue=5, wait=10), measured(queue=5, wait=20), ignoring_wait)

    assert [movement.movement_id for movement in busier.by_priority] == ["south", "north"]
    assert [movement.movement_id for movement in same_load.by_priority] == ["south", "north"]


@given(north=measurements, south=measurements)
def test_scores_stay_on_the_scale_and_the_junction_is_never_above_its_worst_movement(
    north: TrafficMeasurement, south: TrafficMeasurement
) -> None:
    result = assess(north, south)
    scores = [movement.score.value for movement in result.movements]

    assert all(1 <= score <= 10 for score in scores)
    assert min(scores) - 1e-9 <= result.score.value <= max(scores) + 1e-9


@given(measurement=measurements, extra=st.integers(1, 50))
def test_a_longer_queue_never_lowers_the_score(measurement: TrafficMeasurement, extra: int) -> None:
    longer = TrafficMeasurement(
        measurement.queue_length + extra, measurement.longest_wait, measurement.flow_per_minute
    )

    assert assess(longer).load >= assess(measurement).load


@pytest.mark.parametrize(
    "build",
    [
        lambda: CongestionModel(queue_weight=0.6),
        lambda: CongestionModel(queue_weight=-0.1, wait_weight=0.9),
        lambda: CongestionModel(busiest_movement_weight=1.1),
        lambda: CongestionModel(busiest_movement_weight=-0.1),
        lambda: CongestionModel(critical_wait=timedelta(0)),
        lambda: measured(queue=-1),
        lambda: measured(wait=-1),
        lambda: measured(flow=math.nan),
    ],
)
def test_impossible_values_are_rejected(build: Callable[[], object]) -> None:
    with pytest.raises(InvalidValueError):
        build()


def test_missing_or_unexpected_measurement_is_reported() -> None:
    with pytest.raises(InvalidValueError, match="north"):
        CongestionModel().assess(JUNCTION, {SOUTH.movement_id: measured()}, NOW)
    with pytest.raises(InvalidValueError, match="ghost"):
        CongestionModel().assess(
            JUNCTION,
            {
                NORTH.movement_id: measured(),
                SOUTH.movement_id: measured(),
                MovementId("ghost"): measured(),
            },
            NOW,
        )
