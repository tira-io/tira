import ast
from pathlib import Path

import pytest

SRC = Path(__file__).parent.parent / "src"

# What a module must not import, see "Modules" in AGENTS.md
FORBIDDEN = [
    ("tira_auth", ("tira_api", "tira_app")),
    ("tira_app", ("tira_api", "tira_auth")),
    (
        "tira_api",
        (
            "tira_app.authentication",
            "tira_app.checks",
            "tira_app.data.data",
            "tira_app.data.HybridDatabase",
            "tira_app.endpoints",
            "tira_app.tira_model",
        ),
    ),
]


def _imports(file: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


@pytest.mark.parametrize("module, forbidden", FORBIDDEN)
def test_module_boundaries(module, forbidden):
    files = list((SRC / module).rglob("*.py"))
    assert files
    for file in files:
        for name in _imports(file):
            assert not f"{name}.".startswith(tuple(f"{f}." for f in forbidden)), f"{file} must not import {name}"
