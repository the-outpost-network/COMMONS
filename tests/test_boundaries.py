"""The Base never imports a feature, and features import each other only where the
feature documentation lists the link ("How the parts work together"). The same for
templates: each part keeps its own, and uses only the Base's and its own."""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

import pytest

from app.base.features import INSTALLED

APP = Path(__file__).resolve().parents[1] / "app"
SHARED = {"i18n"}  # text for people, used by every part

# What each feature may use besides the Base and Notifications, from the documentation.
LINKS = {
    "forecast": {"resources", "bookings", "tasks"},
    "tasks": {"voting"},
    "money": {"voting", "rentals"},
    "events": {"rentals"},
    "calendar": {"rentals", "bookings", "events", "tasks"},
}


def _part(path: Path) -> str:
    return path.relative_to(APP).parts[0]


def _imported_parts(path: Path) -> set[tuple[str, int]]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names = node.module.split(".")
            if names[0] == "app" and len(names) > 1:
                found.add((names[1], node.lineno))
            elif node.module == "app":
                found.update((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names = alias.name.split(".")
                if names[0] == "app" and len(names) > 1:
                    found.add((names[1], node.lineno))
    return found


def _modules(part: str) -> list[Path]:
    return sorted((APP / part).rglob("*.py"))


def test_every_module_belongs_to_the_base_or_one_feature():
    parts = {"base", *INSTALLED, *SHARED}
    loose = [p.name for p in APP.glob("*.py") if p.name != "__init__.py"]
    unknown = [
        p.name for p in APP.iterdir() if p.is_dir() and p.name not in parts | {"__pycache__"}
    ]
    assert loose == []
    assert unknown == []


@pytest.mark.parametrize("path", _modules("base"), ids=lambda p: str(p.relative_to(APP)))
def test_the_base_imports_no_feature(path):
    features = [
        f"{name} (line {line})" for name, line in _imported_parts(path) if name in INSTALLED
    ]
    assert features == []


@pytest.mark.parametrize(
    "path",
    [p for name in INSTALLED for p in _modules(name)],
    ids=lambda p: str(p.relative_to(APP)),
)
def test_a_feature_imports_another_only_for_a_documented_link(path):
    own = _part(path)
    allowed = {own, "base", "notifications", *SHARED, *LINKS.get(own, set())}
    others = [
        f"{name} (line {line})" for name, line in _imported_parts(path) if name not in allowed
    ]
    assert others == []


def _templates() -> list[Path]:
    return sorted(APP.glob("*/templates/*.html"))


def test_every_template_name_is_used_once():
    """All template folders share one name space, so a name in two would hide one."""
    twice = [n for n, c in Counter(p.name for p in _templates()).items() if c > 1]
    assert twice == []


_USES = re.compile(r"{%-?\s*(?:extends|include|import|from)\s+[\"']([\w./-]+)[\"']")


@pytest.mark.parametrize("path", _templates(), ids=lambda p: str(p.relative_to(APP)))
def test_a_template_uses_only_the_bases_and_its_own_parts_templates(path):
    owner = {p.name: _part(p) for p in _templates()}
    own = _part(path)
    allowed = {own, "base", *LINKS.get(own, set())}
    others = [
        name
        for name in _USES.findall(path.read_text(encoding="utf-8"))
        if owner[name] not in allowed
    ]
    assert others == []
