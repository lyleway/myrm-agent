"""Ensure enable_web_fetch is derived from agent security at every production callsite."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SERVER_ROOT = Path(__file__).resolve().parents[3]

REQUIRED_WIRES: frozenset[str] = frozenset(
    {
        "app/services/agent/params/converter.py",
        "app/core/channel_bridge/agent_executor/execute_preamble/agent.py",
        "app/core/cron/adapters/agent_runner/runner.py",
        "app/core/eval/executor.py",
        "app/services/kanban/task_runner/agent_run.py",
        "app/services/agent/goals/unattended/trigger.py",
        "app/api/voice/agent_bridge/params.py",
        "app/api/voice/realtime.py",
    }
)

_RESOLVER = "resolve_enable_web_fetch"


def _is_resolver_call(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == _RESOLVER


def _imports_resolver(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.ImportFrom) and any(alias.name == _RESOLVER for alias in node.names) for node in ast.walk(tree)
    )


def _passes_resolver_result(tree: ast.Module) -> bool:
    """Whether an ``enable_web_fetch=`` argument is the resolver's result, called inline or bound to a name first.

    A callsite that needs the same decision elsewhere (the web converter also feeds it to the @url fragment) computes
    it once into a name; what must never reach the argument is a literal or a value from any other source.
    """
    resolved_names = {
        target.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and _is_resolver_call(node.value)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "enable_web_fetch":
            value = node.value
            if _is_resolver_call(value) or (isinstance(value, ast.Name) and value.id in resolved_names):
                return True
    return False


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("params(enable_web_fetch=resolve_enable_web_fetch(raw))", True),
        ("on = resolve_enable_web_fetch(raw)\nparams(enable_web_fetch=on)", True),
        ("params(enable_web_fetch=True)", False),
        ("on = other(raw)\nparams(enable_web_fetch=on)", False),
        ("# enable_web_fetch=resolve_enable_web_fetch(raw)\nparams()", False),
    ],
)
def test_only_the_resolver_result_counts_as_wired(source: str, expected: bool) -> None:
    assert _passes_resolver_result(ast.parse(source)) is expected


def test_enable_web_fetch_resolved_at_production_callsites() -> None:
    missing: list[str] = []
    for rel in sorted(REQUIRED_WIRES):
        tree = ast.parse((SERVER_ROOT / rel).read_text(encoding="utf-8"))
        if not _passes_resolver_result(tree):
            missing.append(rel)
        if not _imports_resolver(tree):
            missing.append(f"{rel} (import)")
    assert not missing, f"Missing enable_web_fetch wiring: {missing}"
