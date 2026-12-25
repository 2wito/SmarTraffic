"""Runs the real server and opens the dashboard in a real browser."""

import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Browser, ConsoleMessage, Error, Page, sync_playwright
from tests.fakes import FakeClock

from smart_traffic.api.app import create_app
from smart_traffic.api.system import LiveSettings
from smart_traffic.infrastructure.sqlite.database import SqliteDatabase
from smart_traffic.live import LiveCity
from smart_traffic.simulator.scenario import ScenarioOptions

START = datetime(2026, 3, 5, 22, 30, tzinfo=UTC)
INSTALLED_BROWSERS = ("chrome", "msedge", None)


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        for channel in INSTALLED_BROWSERS:
            try:
                browser = playwright.chromium.launch(channel=channel)
            except Error:
                continue
            yield browser
            browser.close()
            return
        pytest.skip("no browser is installed")


@dataclass
class Site:
    """A dashboard whose time is controlled by the test."""

    city: LiveCity
    clock: FakeClock
    port: int
    is_up: threading.Event

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def pass_time(self, *, simulated: float) -> None:
        """Let simulated seconds pass and wait until the city has caught up."""
        target = self.city.simulated_now() + timedelta(seconds=simulated)
        self.clock.current += timedelta(seconds=simulated / self.city.get_settings().speed)
        deadline = time.monotonic() + 30
        while self.city.simulated_now() < target - timedelta(seconds=1):
            assert time.monotonic() < deadline, "the city does not move"
            time.sleep(0.01)

    @contextmanager
    def serving(self) -> Iterator[None]:
        config = uvicorn.Config(
            create_app(self.city), host="127.0.0.1", port=self.port, log_level="error"
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run)
        thread.start()
        while not server.started:
            assert thread.is_alive()
            time.sleep(0.01)
        self.is_up.set()
        try:
            yield
        finally:
            self.is_up.clear()
            server.should_exit = True
            thread.join()


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


type SiteFactory = Callable[..., Site]


@pytest.fixture
def is_up() -> threading.Event:
    """Set while the server runs."""
    return threading.Event()


@pytest.fixture
def make_site(tmp_path: Path, is_up: threading.Event) -> Iterator[SiteFactory]:
    cities: list[LiveCity] = []

    def factory(*, accident: bool = False) -> Site:
        clock = FakeClock(START)
        city = LiveCity(
            partial(SqliteDatabase, tmp_path / f"ui{len(cities)}.db"),
            clock,
            settings=LiveSettings(speed=10),
            scenario=ScenarioOptions(accident=accident),
        )
        cities.append(city.__enter__())
        return Site(city, clock, free_port(), is_up)

    yield factory
    for city in cities:
        city.__exit__(None, None, None)


@pytest.fixture
def site(make_site: SiteFactory) -> Iterator[Site]:
    site = make_site()
    with site.serving():
        yield site


@pytest.fixture
def page(browser: Browser, is_up: threading.Event) -> Iterator[Page]:
    """A browser of somebody in Israel. Any error in the page fails the test.

    Only failed requests while the server is down are normal.
    """
    context = browser.new_context(timezone_id="Asia/Jerusalem", locale="he-IL")
    page = context.new_page()
    problems: list[str] = []

    def remember(message: ConsoleMessage) -> None:
        if message.type in {"error", "warning"} and is_up.is_set():
            problems.append(message.text)

    page.on("console", remember)
    page.on("pageerror", lambda error: problems.append(str(error)))
    yield page
    context.close()
    assert not problems
