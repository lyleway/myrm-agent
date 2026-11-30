"""Architecture gate: OpenAPI enabled services must fail loud when zero tools load.

Policy: no silent zero-tool agents when OpenAPI services are enabled.
See TOOL_DESIGN_STRATEGY.md §OpenAPI 拒绝 and agent/_factory/_ARCH.md.
"""

from __future__ import annotations

from pathlib import Path

_FACTORY_SRC = Path(__file__).resolve().parents[2] / "src" / "myrm_agent_harness" / "agent" / "_factory"


def _source(name: str) -> str:
    return (_FACTORY_SRC / name).read_text(encoding="utf-8")


def test_openapi_load_failure_is_fail_loud() -> None:
    """The OpenAPI loader must raise openapi_load_failed when enabled services produce zero tools."""
    source = _source("openapi_tools.py")
    assert 'error_code="openapi_load_failed"' in source, (
        "OpenAPI load failures must raise ConfigIncompleteError(openapi_load_failed)"
    )
    assert "enabled_openapi_count > 0 and not openapi_all" in source, "OpenAPI fail-loud guard condition missing"


def test_openapi_budget_failure_remains_fail_loud() -> None:
    """Regression: Turn1 budget guard must remain fail-loud alongside load guard."""
    assert 'error_code="openapi_direct_budget_exceeded"' in _source("openapi_tools.py")


def test_builder_binds_openapi_tools_only_through_the_loader() -> None:
    """The guards live in the loader, so the builder must call it and not bind OpenAPI tools another way."""
    source = _source("builder.py")
    assert "await load_openapi_direct_tools(spec)" in source
    assert "OpenAPIBridge" not in source
