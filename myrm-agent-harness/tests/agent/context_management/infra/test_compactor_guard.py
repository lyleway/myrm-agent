"""Unit tests for CompactorPreflightFence."""

from myrm_agent_harness.agent.context_management.infra.compactor_guard import (
    CompactorPreflightFence,
    estimate_summary_output_margin,
)


def test_compactor_preflight_fence() -> None:
    fence = CompactorPreflightFence(safe_watermark_ratio=0.85)

    # Safe
    v_safe = fence.evaluate_safety(
        messages_tokens=50_000,
        loaded_skills_tokens=10_000,
        prompt_overhead=2_000,
        max_context_tokens=100_000,
    )
    assert v_safe.is_safe is True
    assert v_safe.action_recommended == "proceed"
    assert v_safe.safe_input_budget == 73_000

    # Exceed watermark but within physical window
    v_warn = fence.evaluate_safety(
        messages_tokens=75_000,
        loaded_skills_tokens=12_000,
        prompt_overhead=2_000,
        max_context_tokens=100_000,
    )
    assert v_warn.is_safe is False
    assert v_warn.action_recommended == "slice_history"

    # Complete overflow
    v_overflow = fence.evaluate_safety(
        messages_tokens=95_000,
        loaded_skills_tokens=10_000,
        prompt_overhead=2_000,
        max_context_tokens=100_000,
    )
    assert v_overflow.is_safe is False
    assert v_overflow.action_recommended == "emergency_trim"


def test_compactor_preflight_fence_includes_output_margin_and_tool_overhead() -> None:
    fence = CompactorPreflightFence(safe_watermark_ratio=0.85)
    margin = estimate_summary_output_margin(messages_tokens=28_000, max_context_tokens=32_768)
    assert margin == int(32_768 * 0.15)  # bounded proportionally on 32K window

    verdict = fence.evaluate_safety(
        messages_tokens=20_000,
        loaded_skills_tokens=1_000,
        prompt_overhead=1_000,
        max_context_tokens=32_768,
        output_margin_tokens=margin,
        tool_overhead_tokens=2_000,
    )
    assert verdict.total_estimated_tokens == 20_000 + 1_000 + 1_000 + margin + 2_000
    assert verdict.is_safe is False
    assert verdict.action_recommended == "slice_history"
    assert verdict.safe_input_budget == int(32_768 * 0.85) - (1_000 + 1_000 + margin + 2_000)


def test_estimate_summary_output_margin_scales_across_windows() -> None:
    assert estimate_summary_output_margin(messages_tokens=900_000, max_context_tokens=1_000_000) == 12_000
    assert estimate_summary_output_margin(messages_tokens=115_000, max_context_tokens=128_000) == 12_000
    assert estimate_summary_output_margin(messages_tokens=55_000, max_context_tokens=65_536) == int(65_536 * 0.15)
    assert estimate_summary_output_margin(messages_tokens=28_000, max_context_tokens=32_768) == int(32_768 * 0.15)
