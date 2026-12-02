"""Every test under tests/architecture carries the architecture marker, whatever its file says.

The ``harness-boundary.yml`` job selects ``architecture and not slow``. A marker written by hand can be forgotten, and
then the gate silently skips the very tests that belong to it; the collection hook marks by directory instead.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from tests.conftest import pytest_collection_modifyitems

_TESTS_ROOT = Path(__file__).resolve().parents[1]


class _Item:
    """The part of a collected test the marker hook reads and writes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.marks: list[str] = []

    def get_closest_marker(self, name: str) -> object | None:
        return object() if name in self.marks else None

    def add_marker(self, marker: pytest.MarkDecorator) -> None:
        self.marks.append(marker.name)


def _marked(*relative_paths: str) -> list[bool]:
    items = [_Item(_TESTS_ROOT / relative) for relative in relative_paths]
    pytest_collection_modifyitems(cast("list[pytest.Item]", items))
    return ["architecture" in item.marks for item in items]


class TestMarkerHook:
    def test_a_test_in_the_directory_is_marked_at_any_depth(self) -> None:
        assert _marked("architecture/test_new_gate.py", "architecture/nested/deeper/test_gate.py") == [True, True]

    def test_a_test_outside_the_directory_is_not_marked(self) -> None:
        # A sibling whose name only begins like the directory must not count as inside it.
        assert _marked("agent/test_a.py", "architecture_extras/test_b.py", "toolkits/test_c.py") == [False] * 3


def test_every_collected_architecture_test_carries_the_marker(request: pytest.FixtureRequest) -> None:
    architecture_root = _TESTS_ROOT / "architecture"
    collected = [item for item in request.session.items if Path(item.path).resolve().is_relative_to(architecture_root)]

    assert collected, "this test itself lives in the directory, so the session must contain at least it"
    unmarked = [item.nodeid for item in collected if item.get_closest_marker("architecture") is None]
    assert unmarked == []
