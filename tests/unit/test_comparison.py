from datetime import timedelta

from smart_traffic.comparison import TrafficResult


def test_junction_without_vehicles_has_no_average_wait() -> None:
    assert TrafficResult().average_wait == timedelta(0)


def test_average_is_per_vehicle() -> None:
    result = TrafficResult(vehicles=4, total_wait=timedelta(seconds=10))

    assert result.average_wait == timedelta(seconds=2.5)
