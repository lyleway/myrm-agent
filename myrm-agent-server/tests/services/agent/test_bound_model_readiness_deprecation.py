"""Tests for R11 bound-model three-state readiness and catalog deprecation checks."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import date

import pytest
from myrm_agent_harness.toolkits.llms.catalog import reset_catalog_snapshot, temporary_catalog_entries

from app.services.agent.profile.profile_resolver import ResolvedAgentProfile
from app.services.agent.readiness.model_lifecycle import (
    check_bound_models_lifecycle,
    evaluate_bound_model_state,
)
from app.services.agent.readiness.models import ReadinessCode, ReadinessLevel
from app.services.agent.readiness.resolver import _check_model


@pytest.fixture(autouse=True)
def _clean_catalog() -> Iterator[None]:
    reset_catalog_snapshot()
    yield
    reset_catalog_snapshot()


def _profile(*, model_selection: Mapping[str, object] | None = None) -> ResolvedAgentProfile:
    return ResolvedAgentProfile(
        agent_id="agent-r11",
        skill_ids=(),
        mcp_ids=(),
        enabled_builtin_tools=("web_search",),
        model_selection=dict(model_selection) if model_selection is not None else None,
    )


def _providers_dict(
    *,
    provider_id: str = "openai",
    enabled: bool = True,
    enabled_models: list[str] | None = None,
    stale: bool = False,
    last_refresh_error: str | None = None,
) -> dict[str, object]:
    provider_row: dict[str, object] = {
        "id": provider_id,
        "isEnabled": enabled,
        "apiKeys": [{"id": "k1", "key": "sk-live-test", "isActive": True}],
        "enabledModels": enabled_models if enabled_models is not None else ["gpt-old-dep", "gpt-healthy"],
    }
    if stale:
        provider_row["stale"] = True
    if last_refresh_error:
        provider_row["lastRefreshError"] = last_refresh_error
    return {
        "providers": [provider_row],
        "defaultModelConfig": {
            "baseModel": {
                "primary": {"providerId": provider_id, "model": "gpt-healthy"},
                "fallback": None,
            }
        },
    }


def test_probe_failure_reports_probe_failed_never_unavailable_or_deprecated() -> None:
    with temporary_catalog_entries(
        {
            "openai/gpt-old-dep": {
                "provider": "openai",
                "mode": "chat",
                "status": "deprecated",
                "deprecation_date": "2026-01-01",
            }
        }
    ):
        pdict = _providers_dict(stale=True, last_refresh_error="ETIMEDOUT")
        state = evaluate_bound_model_state("openai", "gpt-old-dep", pdict, today=date(2026, 12, 29))
        assert state.availability == "probe_failed"
        assert state.deprecated is False

        prof = _profile(model_selection={"providerId": "openai", "model": "gpt-old-dep"})
        items = _check_model(prof, pdict)
        assert len(items) == 1
        assert items[0].code == ReadinessCode.MODEL_PROBE_FAILED
        assert items[0].level == ReadinessLevel.WARNING
        assert items[0].availability == "probe_failed"
        assert items[0].settings_path == "/settings/models?provider=openai"


def test_explicit_deprecated_catalog_model_emits_warning_with_migration_deeplink_and_no_rebind() -> None:
    with temporary_catalog_entries(
        {
            "openai/gpt-old-dep": {
                "provider": "openai",
                "mode": "chat",
                "status": "deprecated",
            },
            "openai/gpt-healthy": {
                "provider": "openai",
                "mode": "chat",
                "max_input_tokens": 128_000,
            },
        }
    ):
        pdict = _providers_dict()
        selection = {"providerId": "openai", "model": "gpt-old-dep"}
        prof = _profile(model_selection=selection)

        items = check_bound_models_lifecycle(prof, pdict, today=date(2026, 12, 29))
        assert len(items) == 1
        assert items[0].code == ReadinessCode.MODEL_DEPRECATED
        assert items[0].level == ReadinessLevel.WARNING
        assert items[0].availability == "available"
        assert items[0].names == ("gpt-old-dep",)
        assert items[0].settings_path == "/settings/models?provider=openai"
        # Binding is strictly untouched (zero silent rebinding).
        assert prof.model_selection == {"providerId": "openai", "model": "gpt-old-dep"}

        # Healthy active model yields 0 warnings.
        healthy_prof = _profile(model_selection={"providerId": "openai", "model": "gpt-healthy"})
        assert check_bound_models_lifecycle(healthy_prof, pdict, today=date(2026, 12, 29)) == []


def test_unknown_model_not_in_catalog_is_not_falsely_flagged_deprecated() -> None:
    pdict = _providers_dict(provider_id="custom_gw", enabled_models=["brand-new-custom"])
    state = evaluate_bound_model_state("custom_gw", "brand-new-custom", pdict, today=date(2026, 12, 29))
    assert state.availability == "available"
    assert state.deprecated is False


def test_disabled_provider_or_removed_model_reports_unavailable_primary_blocked_and_fallback_warning() -> None:
    pdict = _providers_dict(enabled=True, enabled_models=["gpt-healthy"])
    primary_gone = _profile(model_selection={"providerId": "openai", "model": "gpt-removed"})
    items_primary = check_bound_models_lifecycle(primary_gone, pdict)
    assert len(items_primary) == 1
    assert items_primary[0].code == ReadinessCode.MODEL_UNAVAILABLE
    assert items_primary[0].level == ReadinessLevel.BLOCKED
    assert items_primary[0].availability == "unavailable"

    fallback_gone = _profile(
        model_selection={
            "providerId": "openai",
            "model": "gpt-healthy",
            "fallbackProviderId": "missing_vendor",
            "fallbackModel": "gone-fallback",
        }
    )
    items_fallback = check_bound_models_lifecycle(fallback_gone, pdict)
    assert len(items_fallback) == 1
    assert items_fallback[0].code == ReadinessCode.MODEL_UNAVAILABLE
    assert items_fallback[0].level == ReadinessLevel.WARNING
    assert items_fallback[0].availability == "unavailable"


def test_discovery_state_map_auth_modes_moa_and_inherited_default_lifecycle() -> None:
    # 1. discoveryState map signals probe_failed even when provider row itself has no stale flag.
    pdict_map: dict[str, object] = {
        "providers": [
            {
                "id": "openai",
                "isEnabled": True,
                "apiKeys": [{"id": "k1", "key": "sk-ok", "isActive": True}],
                "enabledModels": ["gpt-4o"],
            }
        ],
        "discoveryState": {"openai": {"stale": True, "lastRefreshError": "503"}},
    }
    state = evaluate_bound_model_state("openai", "gpt-4o", pdict_map)
    assert state.availability == "probe_failed"

    # 2. Local no-auth (ollama, localhost openai-like) and OAuth providers count as usable auth; disabled/no-auth are unavailable.
    auth_dict: dict[str, object] = {
        "providers": [
            {"id": "ollama", "isEnabled": True, "apiKeys": [], "enabledModels": ["qwen3:8b"]},
            {"id": "xai", "isEnabled": True, "apiKeys": [], "oauthConnected": True, "enabledModels": ["grok-4"]},
            {
                "id": "local_gw",
                "providerType": "openai-like",
                "apiUrl": "http://127.0.0.1:8080/v1",
                "isEnabled": True,
                "apiKeys": [],
                "enabledModels": ["local-m"],
            },
            {"id": "off_p", "isEnabled": False, "apiKeys": [{"isActive": True, "key": "sk-1"}], "enabledModels": ["m1"]},
            {"id": "empty_auth", "isEnabled": True, "apiKeys": [], "enabledModels": ["m2"]},
        ],
        "defaultModelConfig": {
            "baseModel": {
                "primary": {"providerId": "xai", "model": "grok-4"},
                "fallback": None,
            }
        },
    }
    assert evaluate_bound_model_state("ollama", "qwen3:8b", auth_dict).availability == "available"
    assert evaluate_bound_model_state("xai", "grok-4", auth_dict).availability == "available"
    assert evaluate_bound_model_state("local_gw", "local-m", auth_dict).availability == "available"
    assert evaluate_bound_model_state("off_p", "m1", auth_dict).reason == "provider_disabled"
    assert evaluate_bound_model_state("empty_auth", "m2", auth_dict).reason == "provider_no_auth"
    assert evaluate_bound_model_state("missing", "m3", None).reason == "provider_missing"

    # 3. Inherited defaultModelConfig + MoA preset deprecation check.
    with temporary_catalog_entries({"xai/grok-4": {"provider": "xai", "mode": "chat", "status": "deprecated"}}):
        inherited = _profile(model_selection=None)
        dep_items = check_bound_models_lifecycle(inherited, auth_dict, today=date(2026, 12, 29))
        assert len(dep_items) == 1
        assert dep_items[0].code == ReadinessCode.MODEL_DEPRECATED

        moa_prof = ResolvedAgentProfile(
            agent_id="agent-moa-r11",
            skill_ids=(),
            mcp_ids=(),
            enabled_builtin_tools=("web_search",),
            model_selection={"providerId": "ollama", "model": "qwen3:8b"},
            engine_params={
                "moa_overlay": {
                    "enabled": True,
                    "presets": {"default": {"reference_model_selections": [{"providerId": "xai", "model": "grok-4"}]}},
                }
            },
        )
        moa_items = check_bound_models_lifecycle(moa_prof, auth_dict, today=date(2026, 12, 29))
        assert len(moa_items) == 1
        assert moa_items[0].code == ReadinessCode.MODEL_DEPRECATED
        assert moa_items[0].names == ("grok-4",)
