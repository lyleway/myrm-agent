"""Every place that fingerprints an agent's execution unit hands it the digest of its stdio launch secrets.

The fingerprint cannot read the database, so its callers do; a call site that leaves the digest out would key a unit
without the secrets its stdio MCP servers were launched with, and a changed secret would go on being served by the old
process. These tests pin that hand-over in the source: the digest itself is exercised against the real database by
``test_stdio_secrets_digest.py``, and the chain from a changed secret to a new process by
``tests/services/agent/test_stdio_secret_rotation_chain.py``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest


def _called_name(call: ast.Call) -> str | None:
    """The name of `name(...)` and `module.name(...)`; an import alias cannot be followed."""
    if isinstance(call.func, ast.Name):
        return call.func.id
    return call.func.attr if isinstance(call.func, ast.Attribute) else None


def _is_the_digest_read_for_this_wrapper(value: ast.expr) -> bool:
    """``await read_stdio_secrets_digest(...)``: a literal or a stale variable written at the call site is not a read."""
    return (
        isinstance(value, ast.Await)
        and isinstance(value.value, ast.Call)
        and _called_name(value.value) == "read_stdio_secrets_digest"
    )


def _passes_the_stored_digest(call: ast.Call) -> bool:
    return any(
        keyword.arg == "stdio_secrets_digest" and _is_the_digest_read_for_this_wrapper(keyword.value) for keyword in call.keywords
    )


def _fingerprint_calls_missing_the_digest(app_dir: Path) -> list[str]:
    missing: list[str] = []
    for source in app_dir.rglob("*.py"):
        relative = source.relative_to(app_dir.parent).as_posix()
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and _called_name(node) == "compute_execution_fingerprint"
                and not _passes_the_stored_digest(node)
            ):
                missing.append(f"{relative}:{node.lineno}")
    return missing


def test_every_production_fingerprint_call_reads_the_stored_stdio_secrets() -> None:
    """A new place that fingerprints a unit must read the digest instead of silently leaving it out."""
    assert _fingerprint_calls_missing_the_digest(Path(__file__).resolve().parents[4] / "app") == []


@pytest.mark.parametrize(
    "call",
    [
        "compute_execution_fingerprint(wrapper)",
        "compute_execution_fingerprint(wrapper, has_active_goal=False)",
        'compute_execution_fingerprint(wrapper, stdio_secrets_digest="")',
        "compute_execution_fingerprint(wrapper, stdio_secrets_digest=digest)",
        "compute_execution_fingerprint(wrapper, stdio_secrets_digest=read_stdio_secrets_digest(wrapper))",
        "cache.compute_execution_fingerprint(wrapper, **options)",
    ],
)
def test_the_guard_rejects_a_missing_or_stale_digest(tmp_path: Path, call: str) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "site.py").write_text(f"async def run():\n    {call}\n", encoding="utf-8")

    assert _fingerprint_calls_missing_the_digest(app_dir) == ["app/site.py:2"]


def test_the_guard_accepts_the_digest_read_for_the_wrapper(tmp_path: Path) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "site.py").write_text(
        "async def run():\n"
        "    compute_execution_fingerprint(\n"
        "        wrapper, stdio_secrets_digest=await read_stdio_secrets_digest(wrapper)\n"
        "    )\n",
        encoding="utf-8",
    )

    assert _fingerprint_calls_missing_the_digest(app_dir) == []
