"""The web application: a small JSON API and the dashboard that uses it."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Final, Protocol

from fastapi import FastAPI, Request, Response, status
from fastapi.staticfiles import StaticFiles

from smart_traffic.api.schemas import HealthResponse, StatusResponse
from smart_traffic.application.overview import JunctionStatus
from smart_traffic.application.ports import Clock

STATIC_FILES: Final = Path(__file__).parent / "static"
SECURITY_HEADERS: Final = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


class TrafficSystem(Protocol):
    """The running system that the web application shows."""

    @property
    def clock(self) -> Clock:
        """The clock by which the junctions are measured."""
        ...

    @property
    def speed(self) -> float:
        """How many times faster than real time the system runs."""
        ...

    def is_running(self) -> bool:
        """Return whether new measurements are being produced."""
        ...

    def read_overview(self) -> list[JunctionStatus]:
        """Return the state of all junctions. Called from several threads."""
        ...


def create_app(system: TrafficSystem) -> FastAPI:
    """Build the web application for a running system."""
    # The interactive documentation loads code from other sites, so it is off.
    app = FastAPI(title="Smart Traffic", docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def add_security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.get("/api/status")
    def get_status() -> StatusResponse:
        return StatusResponse.of(system.read_overview(), system.clock.now(), system.speed)

    @app.get("/api/health")
    def get_health(response: Response) -> HealthResponse:
        healthy = system.is_running()
        if not healthy:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(healthy=healthy)

    app.mount("/", StaticFiles(directory=STATIC_FILES, html=True), name="dashboard")
    return app
