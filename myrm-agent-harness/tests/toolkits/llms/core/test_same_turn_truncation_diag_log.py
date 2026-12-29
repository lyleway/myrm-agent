"""Tests for same-turn post-response silent truncation diagnostic warning (R5, backend log only)."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from myrm_agent_harness.toolkits.llms.adapters.chat_model.usage_recording import record_usage

_LOGGER = "myrm_agent_harness.toolkits.llms.adapters.chat_model.usage_recording"


def _local_owner(model: str = "ollama/qwen3:8b", api_base: str = "http://127.0.0.1:11434/v1") -> SimpleNamespace:
    return SimpleNamespace(
        model=model,
        model_name=model,
        api_base=api_base,
        custom_llm_provider=None,
        resolved_metadata=None,
    )


def test_same_turn_severe_prompt_drop_emits_one_backend_warning(caplog: pytest.LogCaptureFixture) -> None:
    owner = _local_owner()
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        record_usage(
            owner,  # type: ignore[arg-type]
            {"prompt_tokens": 3_000, "completion_tokens": 120},
            model_name="ollama/qwen3:8b",
            sent_estimated_tokens=10_000,
        )

    warnings = [r for r in caplog.records if "Possible silent prompt truncation" in r.getMessage()]
    assert len(warnings) == 1
    assert "sent_estimated_tokens=10000" in warnings[0].getMessage()
    assert "returned_prompt_tokens=3000" in warnings[0].getMessage()


def test_cross_turn_growth_produces_zero_false_positives(caplog: pytest.LogCaptureFixture) -> None:
    owner = _local_owner()
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        # Turn 1: sent ~3000, returned 3000
        record_usage(
            owner,  # type: ignore[arg-type]
            {"prompt_tokens": 3_000, "completion_tokens": 200},
            model_name="ollama/qwen3:8b",
            sent_estimated_tokens=3_000,
        )
        # Turn 2: sent ~13000, returned 12800 (ratio ~0.98 >= 0.60)
        record_usage(
            owner,  # type: ignore[arg-type]
            {"prompt_tokens": 12_800, "completion_tokens": 200},
            model_name="ollama/qwen3:8b",
            sent_estimated_tokens=13_000,
        )

    warnings = [r for r in caplog.records if "Possible silent prompt truncation" in r.getMessage()]
    assert warnings == []


@pytest.mark.parametrize("usage", [{"prompt_tokens": 0, "completion_tokens": 50}, None])
def test_zero_or_missing_prompt_tokens_never_false_alarms(
    usage: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner = _local_owner()
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        record_usage(
            owner,  # type: ignore[arg-type]
            usage,
            model_name="ollama/qwen3:8b",
            sent_estimated_tokens=10_000,
        )

    warnings = [r for r in caplog.records if "Possible silent prompt truncation" in r.getMessage()]
    assert warnings == []


def test_standard_cloud_endpoint_is_not_flagged(caplog: pytest.LogCaptureFixture) -> None:
    cloud_owner = SimpleNamespace(
        model="openai/gpt-4o",
        model_name="openai/gpt-4o",
        api_base="https://api.openai.com/v1",
        custom_llm_provider="openai",
        resolved_metadata=None,
    )
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        record_usage(
            cloud_owner,  # type: ignore[arg-type]
            {"prompt_tokens": 2_000, "completion_tokens": 100},
            model_name="openai/gpt-4o",
            sent_estimated_tokens=10_000,
        )

    warnings = [r for r in caplog.records if "Possible silent prompt truncation" in r.getMessage()]
    assert warnings == []
