from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.builders import timing

from smart_traffic.domain.identifiers import JunctionId, MovementId, PhaseId
from smart_traffic.domain.junction import Junction
from smart_traffic.domain.movement import Direction, Movement, Turn
from smart_traffic.domain.signal import Phase


@pytest.fixture(autouse=True)
def without_installed_recording(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Give the same city to the tests on a computer that has the data of Zurich."""
    monkeypatch.setattr("smart_traffic.recording.commands.USUAL_PLACE", tmp_path / "none.gz")


type JunctionFactory = Callable[..., Junction]


@pytest.fixture
def make_junction() -> JunctionFactory:
    """Build a valid four-way junction; keyword arguments replace its parts."""

    def factory(**overrides: Any) -> Junction:  # noqa: ANN401
        parts: dict[str, Any] = {
            "junction_id": JunctionId("j1"),
            "name": "Main junction",
            "movements": [
                Movement(MovementId(f"{direction}_{turn}"), direction, turn, 20, 30.0)
                for direction in Direction
                for turn in Turn
            ],
            "phases": [
                Phase(
                    PhaseId(f"{first}_{second}_{turn}"),
                    [MovementId(f"{first}_{turn}"), MovementId(f"{second}_{turn}")],
                )
                for first, second in (("north", "south"), ("east", "west"))
                for turn in Turn
            ],
            "timing": timing(120, 10, 60, 4, 1),
        }
        return Junction(**(parts | overrides))

    return factory
