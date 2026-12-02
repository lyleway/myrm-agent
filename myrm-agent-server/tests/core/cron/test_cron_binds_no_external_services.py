"""A cron run is built with no MCP server and no OpenAPI service.

The harness refuses an agent that has to call a service from a script but cannot run one
(``external_tools_require_shell``). A restricted cron job cannot run scripts whenever ``tools_allowed`` leaves out
code execution, and it stays clear of that refusal only because nothing under ``app/core/cron`` names an
external-service setting. A change that binds services to cron runs has to settle that case first.
"""

from __future__ import annotations

import ast
from pathlib import Path

CRON_ROOT = Path(__file__).resolve().parents[3] / "app" / "core" / "cron"
EXTERNAL_SERVICE_SETTINGS = frozenset({"mcp_cfg", "mcp_config", "mcp_configs", "mcp_servers", "openapi_services"})


def _identifiers(tree: ast.AST) -> set[str]:
    """Every name the module reads, writes, passes by keyword or declares as an argument."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.keyword, ast.arg)) and node.arg:
            names.add(node.arg)
    return names


def test_nothing_under_cron_names_an_external_service_setting() -> None:
    sources = sorted(CRON_ROOT.rglob("*.py"))
    assert sources, f"no cron source found under {CRON_ROOT}"

    named = {
        str(path.relative_to(CRON_ROOT)): found
        for path in sources
        if (found := _identifiers(ast.parse(path.read_text(encoding="utf-8"))) & EXTERNAL_SERVICE_SETTINGS)
    }

    assert named == {}, (
        "cron now names external-service settings; decide what a restricted job without code execution does with "
        f"services only a script can call before binding them: {named}"
    )


def test_the_detector_sees_a_setting_passed_by_keyword_or_read_from_a_profile() -> None:
    tree = ast.parse("params = Params(openapi_services=profile.mcp_servers)\ndef run(mcp_cfg): ...")

    assert _identifiers(tree) & EXTERNAL_SERVICE_SETTINGS == {"openapi_services", "mcp_servers", "mcp_cfg"}
