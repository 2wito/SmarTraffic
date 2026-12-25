from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from smart_traffic.api.app import create_app
from smart_traffic.api.system import LiveSettings, SystemUnavailableError
from smart_traffic.application.city import CityPart
from smart_traffic.application.forecast import Platoon
from smart_traffic.application.overview import JunctionStatus
from smart_traffic.domain.alert import Alert, AlertKind
from smart_traffic.domain.congestion import TrafficMeasurement
from smart_traffic.domain.congestion_model import CongestionModel
from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.junction_signal import GreenPeriod, SignalMode
from smart_traffic.domain.road_link import RoadLink

NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
WEST_LEFT = MovementId("west_left")
LOCAL = "http://127.0.0.1"


class FakeSystem:
    def __init__(self) -> None:
        self.settings = LiveSettings(speed=10)
        self.queue_changes: list[tuple[str, str, int]] = []
        self.statuses: list[JunctionStatus] = []
        self.stopped_parts: list[CityPart] = []
        self.is_available = True

    def real_now(self) -> datetime:
        return NOON

    def simulated_now(self) -> datetime:
        return NOON

    def list_stopped_parts(self) -> list[CityPart]:
        return self.stopped_parts

    def get_settings(self) -> LiveSettings:
        return self.settings

    def change_settings(self, settings: LiveSettings) -> None:
        self.settings = settings

    def change_queue(self, junction_id: str, movement_id: str, change: int) -> int:
        if junction_id == "ghost":
            raise KeyError(junction_id)
        self.queue_changes.append((junction_id, movement_id, change))
        return change // 2

    def read_overview(self) -> list[JunctionStatus]:
        if not self.is_available:
            raise SystemUnavailableError
        return self.statuses


@pytest.fixture
def system() -> FakeSystem:
    return FakeSystem()


@pytest.fixture
def client(system: FakeSystem) -> Iterator[TestClient]:
    with TestClient(create_app(system), base_url=LOCAL) as client:
        yield client


def measured(junction: Junction, queues: dict[MovementId, int]) -> JunctionStatus:
    measurements = {
        movement.movement_id: TrafficMeasurement(
            queues.get(movement.movement_id, 0), timedelta(0), 0.0
        )
        for movement in junction.movements
    }
    congestion = CongestionModel().assess(junction, measurements, NOON)
    return JunctionStatus(junction, congestion, (), None)


def get_status(client: TestClient) -> Any:  # noqa: ANN401
    response = client.get("/api/status")
    assert response.status_code == 200
    return response.json()


def test_system_without_junctions_returns_an_empty_list(client: TestClient) -> None:
    assert get_status(client) == {
        "real_now": "2026-01-01T12:00:00Z",
        "now": "2026-01-01T12:00:00Z",
        "settings": {"speed": 10.0, "smart_lights": True, "green_wave": True},
        "stopped_parts": [],
        "junctions": [],
    }


def test_junction_before_its_first_analysis_has_no_congestion(
    client: TestClient, system: FakeSystem, make_junction: Callable[..., Junction]
) -> None:
    system.statuses = [JunctionStatus(make_junction(name="צומת <b>"), None, (), None)]

    assert get_status(client)["junctions"] == [
        {
            "id": "j1",
            "name": "צומת <b>",
            "congestion": None,
            "alerts": [],
            "signal": None,
            "approaching": [],
        }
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
    system.statuses = [JunctionStatus(junction, None, (alert,), None)]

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

    system.stopped_parts = [CityPart.INGEST]
    response = client.get("/api/health")

    assert (response.status_code, response.json()) == (503, {"healthy": False})
    assert client.get("/api/status").json()["stopped_parts"] == ["ingest"]
    assert client.get("/api/alive").status_code == 200


def test_system_that_does_not_answer_is_reported(client: TestClient, system: FakeSystem) -> None:
    system.is_available = False

    assert client.get("/api/status").status_code == 503
    assert client.get("/api/alive").status_code == 200


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/dashboard.css",
        "/dashboard.js",
        "/junction-map.js",
        "/words.js",
        "/api.js",
        "/clock.js",
        "/settings.js",
        "/queue-editor.js",
        "/icon.svg",
    ],
)
def test_dashboard_files_are_served_with_security_headers(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 200
    assert "default-src 'none'" in response.headers["content-security-policy"]


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/app.py", "/../app.py", "/%2e%2e/app.py"])
def test_nothing_else_is_served(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"speed": 1}, LiveSettings(speed=1)),
        ({"speed": 2.5}, LiveSettings(speed=2.5)),
        ({"smart_lights": False}, LiveSettings(speed=10, smart_lights=False)),
        ({"green_wave": False, "speed": 4}, LiveSettings(speed=4, green_wave=False)),
        ({}, LiveSettings(speed=10)),
    ],
)
def test_only_the_given_settings_change(
    client: TestClient, system: FakeSystem, change: dict[str, Any], expected: LiveSettings
) -> None:
    response = client.patch("/api/settings", json=change)

    assert response.status_code == 200
    assert system.settings == expected
    assert response.json()["speed"] == expected.speed


@pytest.mark.parametrize(
    "body",
    [
        '{"speed": 0}',
        '{"speed": 0.99}',
        '{"speed": 10.01}',
        '{"speed": -3}',
        '{"speed": NaN}',
        '{"speed": "5"}',
        '{"speed": true}',
        '{"smart_lights": "yes"}',
        '{"smart_lights": 1}',
        '{"unknown": 1}',
        "[]",
        "not json",
        "",
    ],
)
def test_impossible_settings_change_nothing(
    client: TestClient, system: FakeSystem, body: str
) -> None:
    headers = {"Content-Type": "application/json"}
    response = client.patch("/api/settings", content=body, headers=headers)

    assert response.status_code == 422
    assert system.settings == LiveSettings(speed=10)


QUEUE = "/api/junctions/j1/movements/west_left/queue"


@pytest.mark.parametrize("change", [-20, -1, 1, 20])
def test_queue_change_returns_what_was_possible(
    client: TestClient, system: FakeSystem, change: int
) -> None:
    response = client.post(QUEUE, json={"change": change})

    assert response.json() == {"changed": change // 2}
    assert system.queue_changes == [("j1", "west_left", change)]


@pytest.mark.parametrize("change", [21, -21, 1.5, "1", None, True, 10**30])
def test_impossible_queue_change_is_rejected(
    client: TestClient, system: FakeSystem, change: object
) -> None:
    assert client.post(QUEUE, json={"change": change}).status_code == 422
    assert not system.queue_changes


def test_queue_of_an_unknown_lane_is_not_found(client: TestClient) -> None:
    path = "/api/junctions/ghost/movements/west_left/queue"

    assert client.post(path, json={"change": 1}).status_code == 404


def test_other_web_sites_cannot_control_the_system(client: TestClient, system: FakeSystem) -> None:
    """A page elsewhere can send simple requests here, or point its own name to us."""
    as_text = {"Content-Type": "text/plain", "Origin": "https://evil.example"}
    simple = client.post(QUEUE, content='{"change": 1}', headers=as_text)
    preflight = client.options(QUEUE, headers={**as_text, "Access-Control-Request-Method": "POST"})
    renamed = client.get("/api/status", headers={"Host": "evil.example"})

    assert simple.status_code == 422
    assert "access-control-allow-origin" not in preflight.headers
    assert renamed.status_code == 400
    assert not system.queue_changes


def test_approaching_vehicles_are_shown(
    client: TestClient, system: FakeSystem, make_junction: Callable[..., Junction]
) -> None:
    first = make_junction(junction_id=JunctionId("a"), name="First")
    second = make_junction(junction_id=JunctionId("b"), name="Second")
    road = RoadLink(
        first.junction_id, WEST_LEFT, second.junction_id, WEST_LEFT, timedelta(seconds=30), 0.8
    )
    platoon = Platoon(road, (NOON + timedelta(seconds=5), NOON + timedelta(seconds=9)))
    system.statuses = [
        JunctionStatus(first, None, (), None),
        JunctionStatus(second, None, (), None, (platoon,)),
    ]

    assert get_status(client)["junctions"][1]["approaching"] == [
        {
            "movement": "west_left",
            "from_name": "First",
            "vehicles": 2,
            "seconds_until_first": 5.0,
        }
    ]


@pytest.mark.parametrize(
    ("ended_ago", "light", "seconds_left"),
    [(-7.5, "green", 7.5), (0, "yellow", None), (3.9, "yellow", None), (4, "red", None)],
)
def test_light_is_shown_with_its_remaining_time(
    client: TestClient,
    system: FakeSystem,
    make_junction: Callable[..., Junction],
    ended_ago: float,
    light: str,
    seconds_left: float | None,
) -> None:
    junction = make_junction()
    green = GreenPeriod(
        junction.junction_id,
        PhaseId("east_west_left"),
        NOON - timedelta(seconds=60),
        NOON - timedelta(seconds=ended_ago),
        SignalMode.EMERGENCY,
    )
    system.statuses = [JunctionStatus(junction, None, (), green)]

    assert get_status(client)["junctions"][0]["signal"] == {
        "movements": ["east_left", "west_left"],
        "light": light,
        "mode": "emergency",
        "seconds_left": seconds_left,
    }
