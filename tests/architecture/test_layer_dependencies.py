"""Fail the build when a layer imports something it must not know about."""

import ast
import sys
from pathlib import Path

import pytest

import smart_traffic

PACKAGE = "smart_traffic"
ROOT = Path(smart_traffic.__file__).parent

ALLOWED_LAYERS = {
    "domain": {"domain"},
    "application": {"application", "domain"},
    "simulator": {"simulator", "application", "domain"},
    "api": {"api", "application", "domain"},
}
ALLOWED_PACKAGES = {"api": {"fastapi", "pydantic"}}


def imported_modules(source: str) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "use absolute imports"
            assert node.module is not None
            if node.module == PACKAGE:
                modules.update(f"{PACKAGE}.{alias.name}" for alias in node.names)
            else:
                modules.add(node.module)
    return modules


def forbidden_imports(source: str, layer: str) -> set[str]:
    allowed = ALLOWED_LAYERS[layer]
    forbidden = set()
    for module in imported_modules(source):
        top, _, rest = module.partition(".")
        if top == PACKAGE:
            is_allowed = rest.split(".")[0] in allowed
        else:
            is_standard = top in sys.stdlib_module_names and top != "sqlite3"
            is_allowed = is_standard or top in ALLOWED_PACKAGES.get(layer, set())
        if not is_allowed:
            forbidden.add(module)
    return forbidden


@pytest.mark.parametrize("layer", ALLOWED_LAYERS)
def test_layer_only_imports_what_it_may(layer: str) -> None:
    files = list((ROOT / layer).rglob("*.py"))
    assert files

    violations = {
        str(path.relative_to(ROOT)): found
        for path in files
        if (found := forbidden_imports(path.read_text(encoding="utf-8"), layer))
    }

    assert violations == {}


@pytest.mark.parametrize(
    "source",
    [
        "import sqlite3",
        "import fastapi",
        "from smart_traffic.infrastructure import db",
        "from smart_traffic import api",
    ],
)
def test_the_check_itself_detects_violations(source: str) -> None:
    assert forbidden_imports(source, "domain")
