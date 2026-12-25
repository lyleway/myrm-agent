"""Product surface SSOT tests."""

from __future__ import annotations

from app.services.features.product_surface import (
    HIDDEN_BUILTIN_AGENT_IDS,
    HIDDEN_PREBUILT_TEMPLATE_IDS,
    is_hidden_builtin_agent,
    is_hidden_prebuilt_template,
)


def test_hidden_builtin_agent_ids() -> None:
    assert "builtin-researcher" in HIDDEN_BUILTIN_AGENT_IDS
    assert is_hidden_builtin_agent("builtin-researcher")
    assert not is_hidden_builtin_agent("builtin-general")


def test_retired_korean_office_preset_stays_hidden_without_a_spec() -> None:
    """A database row that holds the preset id stays out of every list; no spec re-creates it."""
    from app.services.agent.builtin_agent_specs import _BUILTIN_AGENTS

    assert is_hidden_builtin_agent("builtin-ko-office")
    assert "builtin-ko-office" not in {spec.id for spec in _BUILTIN_AGENTS}


def test_hidden_prebuilt_template_ids() -> None:
    assert "research_analysis_squad" in HIDDEN_PREBUILT_TEMPLATE_IDS
    assert is_hidden_prebuilt_template("research_analysis_squad")
    assert not is_hidden_prebuilt_template("general_assistant")
