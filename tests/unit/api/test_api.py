from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.fakes import FakeClock

from smart_traffic.api.app import create_app
from smart_traffic.application.overview import JunctionStatus
from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.congestion import TrafficMeasurement
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.domain.identifiers import MovementId
from smart_traffic.domain.junction import Junction

NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
WEST_LEFT = MovementId("west_left")


class FakeSystem:
    speed = 10.0

    def __init__(self) -> None:
        self.clock = FakeClock(NOON)
        self.statuses: list[JunctionStatus] = []
        self.running = True

    def is_running(self) -> bool:
        return self.running

    def read_overview(self) -> list[JunctionStatus]:
        return self.statuses


@pytest.fixture
def system() -> FakeSystem:
    return FakeSystem()


@pytest.fixture
def client(system: FakeSystem) -> Iterator[TestClient]:
    with TestClient(create_app(system)) as client:
        yield client


def measured(junction: Junction, queues: dict[MovementId, int]) -> JunctionStatus:
    measurements = {
        movement.movement_id: TrafficMeasurement(
            queues.get(movement.movement_id, 0), timedelta(0), 0.0
        )
        for movement in junction.movements
    }
    congestion = CongestionModel().assess(junction, measurements, NOON)
    return JunctionStatus(junction, congestion, ())


def get_status(client: TestClient) -> Any:  # noqa: ANN401
    response = client.get("/api/status")
    assert response.status_code == 200
    return response.json()


def test_system_without_junctions_returns_an_empty_list(client: TestClient) -> None:
    assert get_status(client) == {"now": "2026-01-01T12:00:00Z", "speed": 10.0, "junctions": []}


def test_junction_before_its_first_analysis_has_no_congestion(
    client: TestClient, system: FakeSystem, make_junction: Callable[..., Junction]
) -> None:
    system.statuses = [JunctionStatus(make_junction(name="צומת <b>"), None, ())]

    assert get_status(client)["junctions"] == [
        {"id": "j1", "name": "צומת <b>", "congestion": None, "alerts": []}
    ]


def test_measurement_is_returned_with_the_movement_that_goes_first(
    client: TestClient, system: FakeSystem, make_junction: Callable[..., Junction]
) -> None:
    system.statuses = [measured(make_junction(), {WEST_LEFT: 20})]

    congestion = get_status(client)["junctions"][0]["congestion"]

    west_left = next(item for item in congestion["movements"] if item["id"] == WEST_LEFT)
    assert congestion["first_priority"] == WEST_LEFT
    assert congestion["measured_at"] == "2026-01-01T12:00:00Z"
    assert len(congestion["movements"]) == 8
    assert west_left == {
        "id": "west_left",
        "direction": "west",
        "turn": "left",
        "queue_capacity": 20,
        "score": {"value": 5.5, "level": "moderate"},
        "queue_length": 20,
        "longest_wait_seconds": 0.0,
        "flow_per_minute": 0.0,
    }


def test_nobody_goes_first_when_nobody_waits(
    client: TestClient, system: FakeSystem, make_junction: Callable[..., Junction]
) -> None:
    system.statuses = [measured(make_junction(), {})]

    assert get_status(client)["junctions"][0]["congestion"]["first_priority"] is None


def test_alert_says_where_it_is(
    client: TestClient, system: FakeSystem, make_junction: Callable[..., Junction]
) -> None:
    junction = make_junction()
    alert = Alert(
        junction.junction_id,
        WEST_LEFT,
        AlertKind.POSSIBLE_INCIDENT,
        NOON - timedelta(minutes=6),
        NOON - timedelta(minutes=1),
    )
    system.statuses = [JunctionStatus(junction, None, (alert,))]

    assert get_status(client)["junctions"][0]["alerts"] == [
        {
            "movement_id": "west_left",
            "direction": "west",
            "turn": "left",
            "kind": "possible_incident",
            "started_at": "2026-01-01T11:54:00Z",
        }
    ]


def test_health_reports_a_system_that_stopped(client: TestClient, system: FakeSystem) -> None:
    assert client.get("/api/health").status_code == 200

    system.running = False
    response = client.get("/api/health")

    assert (response.status_code, response.json()) == (503, {"healthy": False})


@pytest.mark.parametrize(
    "path", ["/", "/dashboard.css", "/dashboard.js", "/junction-map.js", "/words.js", "/icon.svg"]
)
def test_dashboard_files_are_served_with_security_headers(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 200
    assert "default-src 'none'" in response.headers["content-security-policy"]


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/app.py", "/../app.py", "/%2e%2e/app.py"])
def test_nothing_else_is_served(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_api_is_read_only(client: TestClient) -> None:
    assert client.post("/api/status").status_code == 405
    assert client.delete("/api/status").status_code == 405
