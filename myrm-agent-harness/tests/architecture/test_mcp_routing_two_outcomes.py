"""Architecture gate: pins the shape of what external routing returns, the removed catalog_invoke artifacts and the absence of a surface switch.

External services are bound as tools or offered to scripts; the result also carries the safety records judged for the
agent's own tools. Every agent is routed by the same budget rule: no field, parameter or profile value selects another
surface. Adding a routing outcome means changing this gate together with the decision.
See FRAMEWORK_DESIGN_PRINCIPLES.md §7 and TOOL_DESIGN_STRATEGY.md §2.5.
"""

from __future__ import annotations

import ast
from pathlib import Path

_HARNESS_SRC = Path(__file__).resolve().parents[2] / "src" / "myrm_agent_harness"


def test_external_tools_result_has_no_catalog_invoke_fields() -> None:
    """ExternalTools must not carry removed catalog_invoke / runtime_tools fields."""
    routing_path = _HARNESS_SRC / "agent" / "_factory" / "external_tools.py"
    tree = ast.parse(routing_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "ExternalTools":
            field_names = {
                stmt.target.id
                for stmt in node.body
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
            }
            assert field_names == {"direct_tools", "skills", "safety"}, field_names
            return
    msg = "ExternalTools not found"
    raise AssertionError(msg)


def test_catalog_invoke_modules_removed() -> None:
    """Removed catalog_invoke implementation files must not reappear."""
    forbidden = [
        _HARNESS_SRC / "agent" / "meta_tools" / "discover_capability" / "capability_invoke_tool.py",
        _HARNESS_SRC / "agent" / "meta_tools" / "discover_capability" / "bind_economics.py",
        _HARNESS_SRC / "agent" / "middlewares" / "capability_catalog_middleware.py",
    ]
    present = [str(p.relative_to(_HARNESS_SRC.parent.parent)) for p in forbidden if p.exists()]
    assert not present, f"Forbidden catalog_invoke files exist: {present}"


def test_mcp_surface_switch_is_removed() -> None:
    """No module, spec field, routing parameter or profile value selects an MCP surface per agent."""
    assert not (_HARNESS_SRC / "agent" / "_factory" / "mcp_surface.py").exists()
    removed_terms = ("mcp_surface_mode", "MCPSurfaceMode", "parse_mcp_surface_mode", "DIRECT_FC")
    hits = sorted(
        str(path.relative_to(_HARNESS_SRC))
        for path in _HARNESS_SRC.rglob("*.py")
        if any(term in path.read_text(encoding="utf-8") for term in removed_terms)
    )
    assert not hits, f"Removed MCP surface terms are back in: {hits}"


def _parameters_of(module: str, function: str) -> list[str]:
    tree = ast.parse((_HARNESS_SRC / "agent" / "_factory" / module).read_text(encoding="utf-8"))
    (found,) = (
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef) and node.name == function
    )
    return [arg.arg for arg in (*found.args.posonlyargs, *found.args.args, *found.args.kwonlyargs)]


def test_mcp_discovery_takes_only_the_servers() -> None:
    assert _parameters_of("mcp_routing.py", "discover_mcp_servers") == ["mcp_servers"]


def test_external_routing_takes_only_the_spec_the_script_switch_and_the_window() -> None:
    """Nothing else can steer the routing: the same spec on the same model is routed the same way for every agent."""
    assert _parameters_of("external_tools.py", "route_external_tools") == [
        "spec",
        "script_execution",
        "context_window",
    ]


def test_session_context_has_no_runtime_capability_catalog() -> None:
    ctx_path = _HARNESS_SRC / "agent" / "middlewares" / "_session_context.py"
    source = ctx_path.read_text(encoding="utf-8")
    assert "runtime_capability_catalog" not in source
    assert "get_runtime_capability_catalog" not in source
