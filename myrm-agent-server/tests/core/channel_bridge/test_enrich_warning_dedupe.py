"""Tests for process-level generation-scoped deduplication of default_fallback warnings (R3)."""

from __future__ import annotations

import logging

import pytest
from myrm_agent_harness.toolkits.llms.catalog import store

from app.core.channel_bridge.model_resolver import enrich_model_context_window
from app.core.types import ModelConfig

_MOD = "app.core.channel_bridge.model_resolver.enrich"


@pytest.fixture(autouse=True)
def _reset_catalog() -> None:
    store.reset_catalog_snapshot()


def test_same_unlisted_builtin_cloud_model_warns_once_across_ten_requests(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger=_MOD):
        for _ in range(10):
            cfg = ModelConfig(model="minimax/MiniMax-Unlisted-R3", api_key="sk-test")
            enriched = enrich_model_context_window(cfg, None)
            assert enriched.max_context_tokens is None
            assert enriched.window_source == "unknown"

    warnings = [r for r in caplog.records if "source=default_fallback" in r.getMessage()]
    assert len(warnings) == 1
    assert "minimax/MiniMax-Unlisted-R3" in warnings[0].getMessage()


def test_different_unlisted_models_each_warn_once(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=_MOD):
        for model_id in ("minimax/Unlisted-A", "minimax/Unlisted-B", "minimax/Unlisted-A"):
            enrich_model_context_window(ModelConfig(model=model_id, api_key="sk-test"), None)

    warnings = [r for r in caplog.records if "source=default_fallback" in r.getMessage()]
    assert len(warnings) == 2


def test_catalog_hot_reload_resets_dedupe_and_re_evaluates_route(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger=_MOD):
        enrich_model_context_window(ModelConfig(model="minimax/Unlisted-HotReload", api_key="sk-test"), None)
        enrich_model_context_window(ModelConfig(model="minimax/Unlisted-HotReload", api_key="sk-test"), None)

    warnings_before = [r for r in caplog.records if "source=default_fallback" in r.getMessage()]
    assert len(warnings_before) == 1

    # Hot-reload snapshot increments catalog_generation() -> dedupe resets and route re-evaluates once.
    store.apply_catalog_overlay({"openai/other-new-model": {"max_input_tokens": 128_000}}, source="test_reload")

    with caplog.at_level(logging.WARNING, logger=_MOD):
        enrich_model_context_window(ModelConfig(model="minimax/Unlisted-HotReload", api_key="sk-test"), None)
        enrich_model_context_window(ModelConfig(model="minimax/Unlisted-HotReload", api_key="sk-test"), None)

    warnings_after = [r for r in caplog.records if "source=default_fallback" in r.getMessage()]
    assert len(warnings_after) == 2

    # Once the hot reload supplies the model window, no further fallback warning is emitted.
    store.apply_catalog_overlay(
        {"minimax/Unlisted-HotReload": {"provider": "minimax", "max_input_tokens": 200_000}},
        source="test_reload_with_model",
    )
    with caplog.at_level(logging.WARNING, logger=_MOD):
        resolved = enrich_model_context_window(
            ModelConfig(model="minimax/Unlisted-HotReload", api_key="sk-test"),
            None,
        )
    assert resolved.max_context_tokens == 200_000
    assert resolved.window_source == "declared"
    warnings_final = [r for r in caplog.records if "source=default_fallback" in r.getMessage()]
    assert len(warnings_final) == 2
