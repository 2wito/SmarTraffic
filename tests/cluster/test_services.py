"""Every service and everything it depends on fails, and no event is lost."""

import signal
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
from tests.cluster.conftest import Cluster, wait_until

from smart_traffic.application.city import CityPart
from smart_traffic.infrastructure.postgres.city_repository import CityRepository
from smart_traffic.recording.recording import Recording
from smart_traffic.recording.zurich import EAST, NORTH

pytestmark = pytest.mark.usefixtures("cluster")


def start_all(cluster: Cluster) -> None:
    cluster.start("ingest", "controller", "connector")
    wait_until(lambda: cluster.count_events() > 20 and cluster.last_green() > 0)


def assert_moving(cluster: Cluster) -> None:
    events, green = cluster.count_events(), cluster.last_green()
    wait_until(lambda: cluster.count_events() > events + 20 and cluster.last_green() > green)


def test_events_reach_the_lights(cluster: Cluster) -> None:
    start_all(cluster)
    assert_moving(cluster)
    wait_until(
        lambda: cluster.value(
            "SELECT count(*) AS value FROM green_periods WHERE mode IN ('adaptive', 'green_wave')"
        )
    )

    cluster.drain()

    assert cluster.missing_events() == {}
    assert cluster.stop("ingest") == cluster.stop("controller") == 0


def test_ingest_that_crashes_loses_nothing(cluster: Cluster) -> None:
    start_all(cluster)
    for _ in range(3):
        cluster.kill("ingest")
        time.sleep(1.5)
        cluster.start("ingest")
        assert_moving(cluster)

    cluster.drain()

    assert cluster.missing_events() == {}


def test_two_ingests_share_the_work(cluster: Cluster) -> None:
    start_all(cluster)
    cluster.start("ingest")
    assert_moving(cluster)
    cluster.kill("ingest")
    assert_moving(cluster)

    cluster.drain()

    assert cluster.missing_events() == {}


def test_second_controller_takes_over(cluster: Cluster) -> None:
    start_all(cluster)
    cluster.start("controller")
    time.sleep(1)

    cluster.kill("controller")

    assert_moving(cluster)
    overlaps = """
        SELECT count(*) AS value FROM green_periods a JOIN green_periods b
        ON a.junction_id = b.junction_id AND a.green_period_id < b.green_period_id
        AND b.started_at_us < a.ends_at_us + 5000000
    """
    assert cluster.value(overlaps) == 0


def test_new_connector_continues_where_the_old_one_stopped(cluster: Cluster) -> None:
    start_all(cluster)
    before = CityRepository(cluster.database).read().reached
    cluster.kill("connector")
    time.sleep(3)

    cluster.start("connector")
    assert_moving(cluster)

    first = CityRepository(cluster.database).read().reached
    assert before < first < before + timedelta(seconds=120)
    cluster.drain()
    assert cluster.missing_events() == {}


def test_city_survives_a_queue_that_does_not_answer(cluster: Cluster) -> None:
    start_all(cluster)
    cluster.queue.pause()
    time.sleep(12)
    parts = CityRepository(cluster.database).list_stopped_parts(timedelta(seconds=5))
    before = cluster.last_green()
    time.sleep(3)
    after = cluster.last_green()
    cluster.queue.resume()

    assert parts == [CityPart.INGEST]
    assert after > before, "the lights must not depend on the queue"
    assert_moving(cluster)
    cluster.drain()
    assert cluster.missing_events() == {}


def test_city_survives_a_database_that_drops_all_connections(cluster: Cluster) -> None:
    start_all(cluster)
    for _ in range(3):
        cluster.value(
            "SELECT count(pg_terminate_backend(pid)) AS value FROM pg_stat_activity "
            "WHERE application_name = 'smart-traffic' AND pid <> pg_backend_pid()"
        )
        time.sleep(0.7)
    assert_moving(cluster)

    cluster.drain()

    assert cluster.missing_events() == {}


def test_nonsense_is_put_aside_and_does_not_hold_up_the_rest(cluster: Cluster) -> None:
    start_all(cluster)
    for number, body in enumerate(("not json", "{}", "[1]", '"\u0000"')):
        cluster.queue.client.send_message(
            QueueUrl=cluster.queue.url,
            MessageBody=body,
            MessageGroupId="broken",
            MessageDeduplicationId=str(number),
        )

    wait_until(lambda: cluster.queue.count(cluster.queue.rejected_url) == 4)
    assert_moving(cluster)


def test_services_prepare_the_same_city_at_the_same_time(cluster: Cluster) -> None:
    for table in ("road_links", "phase_movements", "phases", "movements", "junctions", "city"):
        cluster.database.execute(f"DELETE FROM {table}")

    processes = [cluster.run("prepare") for _ in range(4)]

    assert [process.wait() for process in processes] == [0] * 4
    assert cluster.value("SELECT count(*) AS value FROM junctions") == 3
    assert cluster.value("SELECT count(*) AS value FROM road_links") == 4


def test_preparing_again_changes_nothing(cluster: Cluster) -> None:
    before = CityRepository(cluster.database).read()

    assert cluster.run("prepare", "--speed", "3").wait() == 0

    assert CityRepository(cluster.database).read() == before
    assert cluster.value("SELECT count(*) AS value FROM junctions") == 3


def test_service_without_an_address_explains_what_is_missing(cluster: Cluster) -> None:
    cluster._environment.pop("SMART_TRAFFIC_QUEUE_URL")

    assert cluster.run("ingest").wait() == 2
    assert "SMART_TRAFFIC_QUEUE_URL is not set" in cluster.log("ingest")


def test_dashboard_controls_the_other_services(cluster: Cluster) -> None:
    start_all(cluster)
    cluster.start("dashboard")
    with httpx2.Client(base_url="http://127.0.0.1:8000", timeout=10) as client:

        def is_healthy() -> bool:
            try:
                return client.get("/api/health").status_code == 200
            except httpx2.TransportError:
                return False

        wait_until(is_healthy)
        path = "/api/junctions/center/movements/east_left/queue"
        client.post(path, json={"change": -20}).raise_for_status()
        added = client.post(path, json={"change": 3}).json()["changed"]
        settings = client.patch("/api/settings", json={"speed": 5}).json()
        cluster.kill("controller")
        wait_until(lambda: client.get("/api/status").json()["stopped_parts"] == ["controller"])

    assert added == 3
    assert settings["speed"] == 5
    assert cluster.run("check-alive", "ingest").wait() == 0
    assert cluster.stop("dashboard") in {0, -signal.SIGTERM}


def test_real_junction_is_added_to_a_city_that_already_runs(
    cluster: Cluster, tmp_path: Path
) -> None:
    seconds = 16 * 24 * 3600
    recording = Recording(
        started_at=datetime(2019, 1, 7, tzinfo=UTC),
        seconds=seconds,
        arrivals={NORTH: tuple(range(0, seconds, 9)), EAST: tuple(range(0, seconds, 7))},
        greens={NORTH: (), EAST: ()},
        disturbed=(),
    )
    start_all(cluster)
    cluster.kill("connector")
    (tmp_path / "data").mkdir()
    recording.save(tmp_path / "data" / "zurich.json.gz")

    assert cluster.run("connector").wait() == 2
    assert "zurich" in cluster.log("connector")

    assert cluster.run("prepare").wait() == 0
    cluster.kill("controller")
    cluster.start("controller", "connector")
    wait_until(
        lambda: cluster.value(
            "SELECT count(*) AS value FROM green_periods "
            "WHERE junction_id = 'zurich' AND mode = 'adaptive'"
        )
    )
    cluster.drain()
    assert cluster.missing_events() == {}
