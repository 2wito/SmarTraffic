"""Starts the services as real processes, with a real database and an imitation of SQS."""

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from tests.databases import empty_postgres_url

from smart_traffic.infrastructure.messaging.sqs import connect
from smart_traffic.infrastructure.postgres.database import PostgresDatabase

# The imitation accepts any identity.
AWS = {
    "AWS_ACCESS_KEY_ID": "test",
    "AWS_SECRET_ACCESS_KEY": "test",
    "AWS_DEFAULT_REGION": "eu-central-1",
}


def wait_until(condition: Callable[[], object], seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.1)


class Queue:
    """A local server that behaves like SQS."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self._port: int = probe.getsockname()[1]
        for name, value in AWS.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("AWS_ENDPOINT_URL_SQS", f"http://127.0.0.1:{self._port}")
        self._process = subprocess.Popen(
            [sys.executable, "-m", "moto.server", "--port", str(self._port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_until(self._is_up)
        self.client = connect()
        self.rejected_url = self._create("rejected.fifo", {})
        rejected = self.client.get_queue_attributes(
            QueueUrl=self.rejected_url, AttributeNames=["QueueArn"]
        )
        redrive = {
            "deadLetterTargetArn": rejected["Attributes"]["QueueArn"],
            "maxReceiveCount": "10",
        }
        self.url = self._create(
            "events.fifo", {"RedrivePolicy": json.dumps(redrive), "VisibilityTimeout": "5"}
        )

    def count(self, url: str | None = None) -> int:
        """Return how many messages are waiting or being processed."""
        attributes = self.client.get_queue_attributes(
            QueueUrl=url or self.url, AttributeNames=["All"]
        )["Attributes"]
        names = ("ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible")
        return sum(int(attributes[name]) for name in names)  # type: ignore[index,misc]

    def pause(self) -> None:
        """Stop answering, as if the network failed."""
        self._process.send_signal(signal.SIGSTOP)

    def resume(self) -> None:
        self._process.send_signal(signal.SIGCONT)

    def close(self) -> None:
        self._process.kill()
        self._process.wait()

    def _is_up(self) -> bool:
        with socket.socket() as probe:
            return probe.connect_ex(("127.0.0.1", self._port)) == 0

    def _create(self, name: str, attributes: dict[str, str]) -> str:
        fifo = {"FifoQueue": "true", **attributes}
        return self.client.create_queue(QueueName=name, Attributes=fifo)["QueueUrl"]  # type: ignore[arg-type]


class Cluster:
    """The services of one city."""

    def __init__(self, url: str, queue: Queue, logs: Path) -> None:
        self.queue = queue
        self.database = PostgresDatabase.connect(url)
        self._logs = logs
        self._environment = os.environ | {
            "SMART_TRAFFIC_DATABASE_URL": url,
            "SMART_TRAFFIC_QUEUE_URL": queue.url,
            "SMART_TRAFFIC_REJECTED_QUEUE_URL": queue.rejected_url,
        }
        self._processes: defaultdict[str, list[subprocess.Popen[bytes]]] = defaultdict(list)
        self.run("prepare", "--speed", "10").wait()

    def run(self, command: str, *options: str) -> "subprocess.Popen[bytes]":
        with (self._logs / f"{command}.log").open("ab") as log:
            return subprocess.Popen(
                [sys.executable, "-m", "smart_traffic", command, *options],
                env=self._environment,
                cwd=self._logs,
                stdout=log,
                stderr=subprocess.STDOUT,
            )

    def start(self, *parts: str) -> None:
        for part in parts:
            self._processes[part].append(self.run(part))

    def kill(self, part: str) -> None:
        """End the oldest process of a part at once, without a chance to clean up."""
        process = self._processes[part].pop(0)
        process.kill()
        process.wait()

    def stop(self, part: str) -> int:
        """Ask the oldest process of a part to end, and return its exit code."""
        process = self._processes[part].pop(0)
        process.terminate()
        return process.wait(15)

    def close(self) -> None:
        for processes in self._processes.values():
            for process in processes:
                process.kill()
                process.wait()
        self.database.close()

    def log(self, part: str) -> str:
        return (self._logs / f"{part}.log").read_text()

    def value(self, query: str) -> int:
        row = self.database.execute(query).fetchone()
        assert row is not None
        return int(row["value"] or 0)

    def count_events(self) -> int:
        return self.value("SELECT count(*) AS value FROM sensor_events")

    def last_green(self) -> int:
        return self.value("SELECT max(started_at_us) AS value FROM green_periods")

    def missing_events(self) -> dict[str, set[int]]:
        """Return the numbers of the events that were sent but not stored.

        Every connector counts its events, so a lost one leaves a gap.
        """
        runs: defaultdict[str, set[int]] = defaultdict(set)
        for row in self.database.execute("SELECT event_id FROM sensor_events"):
            match = re.fullmatch(r"(sim-\w+)-(\d+)", row["event_id"])
            assert match is not None
            runs[match[1]].add(int(match[2]))
        gaps = {run: set(range(1, max(seen) + 1)) - seen for run, seen in runs.items()}
        return {run: gap for run, gap in gaps.items() if gap}

    def drain(self) -> None:
        """Stop the traffic and wait until everything that was sent is stored."""
        assert self.stop("connector") == 0
        wait_until(lambda: self.queue.count() == 0)


@pytest.fixture
def cluster(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Cluster]:
    with (
        empty_postgres_url() as url,
        closing(Queue(monkeypatch)) as queue,
        closing(Cluster(url, queue, tmp_path)) as cluster,
    ):
        try:
            yield cluster
        finally:
            for log in tmp_path.glob("*.log"):
                print(f"--- {log.name}\n{log.read_text()[-3000:]}")
