"""A zone read followed by a hand-written UTC tag is the inline form of ``as_utc``, and it goes through the helper.

A call ``<value>.replace(tzinfo=UTC)`` is flagged when the same scope reads the receiver's ``tzinfo`` in an ``if`` or a
ternary test. The helper lives in the harness (``myrm_agent_harness.api.as_utc``) and owns both halves of the rule (an
aware value converts to UTC, a calendar extreme raises ``ValueError``), so a boundary that tags by hand can drift from
it. The scan matches the pattern rather than function names, so a renamed copy is caught too.

A read in one function never excuses a tag in another: each scope is compared with its own statements only.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

_APP_ROOT = Path(__file__).resolve().parents[2] / "app"
_TESTS_ROOT = Path(__file__).resolve().parents[2] / "tests"
_SCOPE_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _is_utc(node: ast.expr) -> bool:
    """``UTC`` from ``datetime``, or ``timezone.utc`` spelled either way."""
    return (isinstance(node, ast.Name) and node.id == "UTC") or (isinstance(node, ast.Attribute) and node.attr in {"utc", "UTC"})


def _tag_receiver(node: ast.Call) -> ast.expr | None:
    """The ``<value>`` of ``<value>.replace(tzinfo=UTC)``, or ``None`` for any other call."""
    if (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "replace"
        and not node.args
        and len(node.keywords) == 1
        and node.keywords[0].arg == "tzinfo"
        and _is_utc(node.keywords[0].value)
    ):
        return node.func.value
    return None


def _own_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """Every node of ``scope`` that is not inside a function or class nested in it."""
    pending = list(ast.iter_child_nodes(scope))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _SCOPE_TYPES):
            pending.extend(ast.iter_child_nodes(node))


def unnormalised_tag_lines(source: str) -> list[int]:
    """Line numbers of UTC tags whose receiver's ``tzinfo`` a test in the same scope reads."""
    tree = ast.parse(source)
    flagged: list[int] = []
    for scope in (tree, *(node for node in ast.walk(tree) if isinstance(node, _SCOPE_TYPES))):
        nodes = list(_own_nodes(scope))
        zone_reads = {
            ast.unparse(attribute.value)
            for node in nodes
            if isinstance(node, (ast.If, ast.IfExp))
            for attribute in ast.walk(node.test)
            if isinstance(attribute, ast.Attribute) and attribute.attr == "tzinfo"
        }
        flagged.extend(
            node.lineno
            for node in nodes
            if isinstance(node, ast.Call)
            if (receiver := _tag_receiver(node)) is not None and ast.unparse(receiver) in zone_reads
        )
    return sorted(set(flagged))


def _python_files(root: Path) -> list[Path]:
    return sorted(root.rglob("*.py"))


def unnormalised_sites(root: Path) -> list[str]:
    """``relative/path.py:line`` of every flagged tag under ``root``."""
    sites: list[str] = []
    for path in _python_files(root):
        source = path.read_text(encoding="utf-8")
        # A tag can only be flagged in a file that names ``tzinfo``; skipping the rest keeps the scan quick.
        if "tzinfo" in source:
            relative = path.relative_to(root).as_posix()
            sites.extend(f"{relative}:{line}" for line in unnormalised_tag_lines(source))
    return sites


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        ("if x.tzinfo is None:\n    x = x.replace(tzinfo=UTC)", [2]),
        ("y = v.replace(tzinfo=UTC) if v.tzinfo is None else v.astimezone(UTC)", [1]),
        ("a = m if m.tzinfo else m.replace(tzinfo=UTC)", [1]),
        ("def f(d):\n    if d.tzinfo is None:\n        return d.replace(tzinfo=timezone.utc)", [3]),
        ("if isinstance(v, datetime) and v.tzinfo is None:\n    return v.replace(tzinfo=UTC)", [2]),
        ("if row.created_at.tzinfo is None:\n    t = row.created_at.replace(tzinfo=UTC)", [2]),
        ("class K:\n    if k.tzinfo is None:\n        d = k.replace(tzinfo=UTC)", [3]),
    ],
)
def test_the_detector_flags_a_tag_after_its_zone_is_read(source: str, lines: list[int]) -> None:
    assert unnormalised_tag_lines(source) == lines


@pytest.mark.parametrize(
    "source",
    [
        "x = datetime.min.replace(tzinfo=UTC)",
        "x = s.replace(tzinfo=ZoneInfo('Asia/Shanghai'))",
        "x = dt.replace(tzinfo=None)",
        "x = dt.astimezone(UTC)",
        "x = as_utc(dt)",
    ],
)
def test_the_detector_lets_other_zone_writes_and_helper_calls_through(source: str) -> None:
    assert unnormalised_tag_lines(source) == []


def test_a_zone_read_in_another_function_does_not_excuse_a_tag() -> None:
    source = "def g(m):\n    if m.tzinfo is None:\n        return None\n\n\ndef h(m):\n    return m.replace(tzinfo=UTC)"

    assert unnormalised_tag_lines(source) == []


def test_the_scan_reaches_the_whole_source_tree() -> None:
    assert len(_python_files(_APP_ROOT)) > 1000


@pytest.mark.parametrize("root", [_APP_ROOT, _TESTS_ROOT], ids=["app", "tests"])
def test_no_zone_is_tagged_by_hand(root: Path) -> None:
    sites = unnormalised_sites(root)

    assert sites == [], (
        f"{sites}: a zone is read and then tagged UTC by hand. Call "
        "`myrm_agent_harness.api.as_utc` instead: it reads a naive value as UTC, converts an aware one, "
        "and raises ValueError for a calendar extreme."
    )
