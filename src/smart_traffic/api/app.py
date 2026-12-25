"""The web application: a small JSON API and the dashboard that uses it."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Final

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from smart_traffic.api.schemas import (
    HealthResponse,
    QueueChange,
    QueueChangeResponse,
    SettingsChange,
    SettingsView,
    StatusResponse,
)
from smart_traffic.api.system import SystemUnavailableError, TrafficSystem
from smart_traffic.domain.identifiers import JunctionId, MovementId

STATIC_FILES: Final = Path(__file__).parent / "static"
LOCAL_HOSTS: Final = ["127.0.0.1", "localhost"]
SECURITY_HEADERS: Final = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


def create_app(system: TrafficSystem) -> FastAPI:
    """Build the web application for a running system."""
    # The interactive documentation loads code from other sites, so it is off.
    app = FastAPI(title="Smart Traffic", docs_url=None, redoc_url=None)
    # There is no login, so other web sites must not reach the API under their name.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

    @app.middleware("http")
    async def add_security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.exception_handler(RequestValidationError)
    async def explain_invalid_request(_: Request, error: RequestValidationError) -> Response:
        # The rejected value is left out: some values, such as NaN, are not valid JSON.
        problems = [{"field": item["loc"][-1], "problem": item["msg"]} for item in error.errors()]
        return JSONResponse({"detail": problems}, status.HTTP_422_UNPROCESSABLE_CONTENT)

    @app.exception_handler(SystemUnavailableError)
    async def explain_unavailable(_: Request, __: SystemUnavailableError) -> Response:
        return JSONResponse(
            {"detail": "the system is not available right now"},
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    @app.get("/api/alive")
    def get_alive() -> HealthResponse:
        # Tells whether to restart this server, so it says nothing about the others.
        return HealthResponse(healthy=True)

    @app.get("/api/status")
    def get_status() -> StatusResponse:
        return StatusResponse.of(
            system.read_overview(),
            real_now=system.real_now(),
            now=system.simulated_now(),
            settings=system.get_settings(),
            stopped_parts=system.list_stopped_parts(),
        )

    @app.get("/api/health")
    def get_health(response: Response) -> HealthResponse:
        healthy = not system.list_stopped_parts()
        if not healthy:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(healthy=healthy)

    @app.patch("/api/settings")
    def change_settings(change: SettingsChange) -> SettingsView:
        settings = replace(system.get_settings(), **change.model_dump(exclude_none=True))
        system.change_settings(settings)
        return SettingsView.of(settings)

    @app.post("/api/junctions/{junction_id}/movements/{movement_id}/queue")
    def change_queue(
        junction_id: str, movement_id: str, change: QueueChange
    ) -> QueueChangeResponse:
        try:
            changed = system.change_queue(
                JunctionId(junction_id), MovementId(movement_id), change.change
            )
        except LookupError as error:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown junction or lane") from error
        return QueueChangeResponse(changed=changed)

    app.mount("/", StaticFiles(directory=STATIC_FILES, html=True), name="dashboard")
    return app
