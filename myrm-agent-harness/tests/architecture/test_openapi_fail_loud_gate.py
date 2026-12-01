"""Architecture gate: an external tool the agent cannot use stops the assembly, it never vanishes silently.

Policy: no silent zero-tool agents when OpenAPI services are enabled, and no skill handed to an agent that cannot run
scripts. A service too large for the Turn1 budget is routed to scripts, not refused.
See TOOL_DESIGN_STRATEGY.md §OpenAPI 拒绝 and agent/_factory/_ARCH.md.
"""

from __future__ import annotations

import ast
from pathlib import Path

_FACTORY_SRC = Path(__file__).resolve().parents[2] / "src" / "myrm_agent_harness" / "agent" / "_factory"


def _tree(name: str) -> ast.Module:
    return ast.parse((_FACTORY_SRC / name).read_text(encoding="utf-8"))


def _error_codes(tree: ast.AST) -> set[str]:
    """The ``error_code`` literal of every ``ConfigIncompleteError(...)`` built in *tree*."""
    return {
        keyword.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ConfigIncompleteError"
        for keyword in node.keywords
        if keyword.arg == "error_code"
        and isinstance(keyword.value, ast.Constant)
        and isinstance(keyword.value.value, str)
    }


def _referenced_names(tree: ast.AST) -> set[str]:
    """Every name *tree* imports or uses."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.alias):
            names.add(node.name)
    return names


def test_openapi_load_failure_is_fail_loud() -> None:
    """The OpenAPI router must raise ``openapi_load_failed`` when enabled services produce no endpoint."""
    assert "openapi_load_failed" in _error_codes(_tree("openapi_routing.py"))


def test_a_skill_is_refused_when_the_agent_cannot_run_scripts() -> None:
    """Skills are called from scripts: the external-tool router must refuse them for an agent without script execution."""
    assert "external_tools_require_shell" in _error_codes(_tree("external_tools.py"))


def test_no_service_is_refused_for_its_size() -> None:
    """A service over the Turn1 budget is offered to scripts; no factory module may refuse it for its size."""
    codes = {
        code for path in _FACTORY_SRC.glob("*.py") for code in _error_codes(ast.parse(path.read_text(encoding="utf-8")))
    }
    assert "openapi_direct_budget_exceeded" not in codes


def test_builder_binds_external_tools_only_through_the_router() -> None:
    """The guards live in the router, so the builder must call it and not load or route services another way."""
    names = _referenced_names(_tree("builder.py"))
    assert "route_external_tools" in names
    assert names.isdisjoint({"OpenAPIBridge", "load_openapi_services", "discover_mcp_servers"})
