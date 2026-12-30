"""Tests for max_output_tokens override precedence over static catalog ceilings (R4)."""

from __future__ import annotations

from types import SimpleNamespace

from myrm_agent_harness.agent.streaming.recovery.context_pressure_gate import _resolve_model_output_ceiling
from myrm_agent_harness.agent.streaming.recovery.stream_recovery_budget import StreamOutputBudgetMixin
from myrm_agent_harness.core.config.model_identity import ModelIdentity, ResolvedModelMetadata
from myrm_agent_harness.toolkits.llms.catalog import store
from myrm_agent_harness.toolkits.llms.core.reasoning_profile import apply_thinking_headroom
from myrm_agent_harness.toolkits.llms.ephemeral_output_tokens import (
    get_ephemeral_max_output_tokens,
    reset_ephemeral_max_output_tokens,
)
from myrm_agent_harness.toolkits.llms.utils.model_utils import clamp_budget_to_model_ceiling


def test_resolve_model_output_ceiling_prefers_resolved_metadata_over_static_catalog() -> None:
    with store.temporary_catalog_entries({"openai/gpt-custom-cap": {"provider": "openai", "max_output_tokens": 4_096}}):
        llm = SimpleNamespace(
            model_name="openai/gpt-custom-cap",
            max_output_tokens=16_384,
            resolved_metadata=ResolvedModelMetadata(
                identity=ModelIdentity.from_provider_model("openai", "gpt-custom-cap"),
                max_output_tokens=32_768,
            ),
        )
        assert _resolve_model_output_ceiling(llm) == 32_768  # type: ignore[arg-type]


def test_resolve_model_output_ceiling_prefers_llm_explicit_attr_over_static_catalog() -> None:
    with store.temporary_catalog_entries({"openai/gpt-custom-cap": {"provider": "openai", "max_output_tokens": 4_096}}):
        llm = SimpleNamespace(
            model_name="openai/gpt-custom-cap",
            max_output_tokens=16_384,
            resolved_metadata=ResolvedModelMetadata(
                identity=ModelIdentity.from_provider_model("openai", "gpt-custom-cap"),
            ),
        )
        assert _resolve_model_output_ceiling(llm) == 16_384  # type: ignore[arg-type]


def test_clamp_budget_to_model_ceiling_override_beats_static_catalog() -> None:
    with store.temporary_catalog_entries({"openai/o3": {"provider": "openai", "max_output_tokens": 8_192}}):
        # Without override, static 8192 clamps 32768 -> 8192.
        assert clamp_budget_to_model_ceiling("openai/o3", 32_768, accepted=4_096) == 8_192
        # With override 65536, static 8192 does NOT cap the upward adjustment.
        assert (
            clamp_budget_to_model_ceiling(
                "openai/o3",
                32_768,
                accepted=4_096,
                override_ceiling=65_536,
            )
            == 32_768
        )
        # With lower override 12000, override clamps 32768 -> 12000.
        assert (
            clamp_budget_to_model_ceiling(
                "openai/o3",
                32_768,
                accepted=4_096,
                override_ceiling=12_000,
            )
            == 12_000
        )


def test_stream_output_budget_mixin_respects_resolved_metadata_max_output_tokens() -> None:
    class _Harness(StreamOutputBudgetMixin):
        def __init__(self, llm: object) -> None:
            self._ctx = SimpleNamespace(llm=llm)  # type: ignore[assignment]

    reset_ephemeral_max_output_tokens()
    try:
        with store.temporary_catalog_entries(
            {"openai/o3": {"provider": "openai", "max_output_tokens": 8_192}}
        ):
            llm = SimpleNamespace(
                model_name="openai/o3",
                max_tokens=4_096,
                model_kwargs={},
                resolved_metadata=ResolvedModelMetadata(
                    identity=ModelIdentity.from_provider_model("openai", "o3"),
                    max_output_tokens=32_768,
                ),
            )
            harness = _Harness(llm)
            harness._boost_output_tokens(retries=1)  # 3x * 4096 = 12288, allowed by 32768 override
            assert get_ephemeral_max_output_tokens() == 12_288
    finally:
        reset_ephemeral_max_output_tokens()


def test_apply_thinking_headroom_respects_override_ceiling_over_static_catalog() -> None:
    with store.temporary_catalog_entries(
        {"openai/o3": {"provider": "openai", "max_output_tokens": 8_192}}
    ):
        llm_kwargs: dict[str, object] = {"max_tokens": 4_096, "reasoning_effort": "high"}
        apply_thinking_headroom("openai/o3", llm_kwargs, override_ceiling=32_768, provider="openai")
        assert llm_kwargs["max_tokens"] == 32_768
