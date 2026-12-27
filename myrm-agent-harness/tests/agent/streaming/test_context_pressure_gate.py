"""Unit tests for the deterministic pre-send context pressure gate."""

from __future__ import annotations

from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage

from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
    RUNTIME_CLAMPED_WINDOWS_KEY,
    resolve_llm_route_key,
)
from myrm_agent_harness.agent.streaming.recovery.context_pressure_gate import (
    CONTEXT_OVERFLOW_TERMINAL_CODE,
    DEFAULT_MAX_CONTEXT_TOKENS,
    ContextPressureConfig,
    effective_reserve_tokens,
    estimate_request_tokens,
    is_presumed_overflow,
    preflight_budget,
    presumed_budget,
    resolve_effective_config,
    run_preflight_compact,
)


class _Generic400Error(Exception):
    status_code = 400


def _messages(n: int) -> list:
    out: list = []
    for i in range(n):
        out.append(HumanMessage(content=f"question {i} " + "x" * 200))
        out.append(AIMessage(content=f"answer {i} " + "y" * 200))
    return out


def test_config_resolve_defaults_on_missing() -> None:
    cfg = ContextPressureConfig.resolve(None)
    assert cfg.max_context_tokens == DEFAULT_MAX_CONTEXT_TOKENS == 128_000
    assert preflight_budget(cfg) == 102_400


def test_config_resolve_clamps_invalid() -> None:
    cfg = ContextPressureConfig.resolve({"context_pressure_config": {"max_context_tokens": -1}})
    assert cfg.max_context_tokens == 128_000


def test_config_resolve_custom_mapping() -> None:
    cfg = ContextPressureConfig.resolve(
        {"context_pressure_config": {"max_context_tokens": 100_000, "preflight_ratio": 0.5}}
    )
    assert preflight_budget(cfg) == 50_000
    assert presumed_budget(cfg) == 85_000


def test_effective_config_prefers_explicit_mapping() -> None:
    llm = SimpleNamespace(max_input_tokens=1_000_000)
    cfg = resolve_effective_config({"context_pressure_config": {"max_context_tokens": 50_000}}, llm)
    assert cfg.max_context_tokens == 50_000


def test_effective_config_partial_override_preserves_1m_model_window() -> None:
    """Partial overrides like preflight_ratio must never shadow a 1M model with 128K/200K."""
    llm = SimpleNamespace(max_input_tokens=1_000_000)
    cfg = resolve_effective_config({"context_pressure_config": {"preflight_ratio": 0.75}}, llm)
    assert cfg.max_context_tokens == 1_000_000
    assert cfg.preflight_ratio == 0.75
    assert preflight_budget(cfg) == 750_000


def test_effective_config_uses_model_window() -> None:
    llm = SimpleNamespace(max_input_tokens=1_000_000)
    cfg = resolve_effective_config(None, llm)
    assert cfg.max_context_tokens == 1_000_000
    assert preflight_budget(cfg) == 800_000


def test_effective_config_falls_back_to_default() -> None:
    cfg = resolve_effective_config(None, SimpleNamespace())
    assert cfg.max_context_tokens == 128_000


def test_preflight_budget_proportional_reserve_for_small_windows() -> None:
    """Default 20K reserve switches to 15% proportional reserve on 16K/32K windows."""
    cfg_16k = resolve_effective_config(None, SimpleNamespace(max_input_tokens=16_000))
    assert effective_reserve_tokens(cfg_16k) == 2_400
    assert preflight_budget(cfg_16k) == 12_800

    cfg_16k_bin = resolve_effective_config(None, SimpleNamespace(max_input_tokens=16_384))
    assert preflight_budget(cfg_16k_bin) == 13_107

    cfg_32k = resolve_effective_config(None, SimpleNamespace(max_input_tokens=32_768))
    assert effective_reserve_tokens(cfg_32k) == 4_915
    assert preflight_budget(cfg_32k) == 26_214

    cfg_32k_high_ratio = resolve_effective_config(
        {"context_pressure_config": {"preflight_ratio": 0.85}},
        SimpleNamespace(max_input_tokens=32_768),
    )
    assert preflight_budget(cfg_32k_high_ratio) == 27_852

    for window, expected_budget in ((128_000, 102_400), (200_000, 160_000), (1_000_000, 800_000)):
        cfg = resolve_effective_config(None, SimpleNamespace(max_input_tokens=window))
        assert preflight_budget(cfg) == expected_budget


def test_preflight_budget_honors_explicit_valid_reserve_and_caps_impossible_reserve() -> None:
    llm = SimpleNamespace(max_input_tokens=32_768)
    explicit_valid = resolve_effective_config({"context_pressure_config": {"reserve_tokens": 10_000}}, llm)
    assert explicit_valid.reserve_tokens_explicit is True
    assert effective_reserve_tokens(explicit_valid) == 10_000
    assert preflight_budget(explicit_valid) == 22_768

    explicit_impossible = resolve_effective_config({"context_pressure_config": {"reserve_tokens": 40_000}}, llm)
    assert effective_reserve_tokens(explicit_impossible) == 4_915
    assert preflight_budget(explicit_impossible) == 26_214


def test_preflight_budget_uses_model_output_ceiling_for_default_reserve() -> None:
    llm = SimpleNamespace(max_input_tokens=128_000, max_output_tokens=4_096)
    cfg = resolve_effective_config({"context_pressure_config": {"preflight_ratio": 0.90}}, llm)
    assert effective_reserve_tokens(cfg) == 4_096
    assert preflight_budget(cfg) == 115_200


def test_effective_config_respects_run_scoped_route_clamp() -> None:
    primary = SimpleNamespace(model="claude-opus-4.6", api_base="https://gw-a.example/v1", max_input_tokens=1_000_000)
    backup = SimpleNamespace(model="gemini-2.5-pro", api_base="https://gw-b.example/v1", max_input_tokens=1_000_000)
    raw = {RUNTIME_CLAMPED_WINDOWS_KEY: {resolve_llm_route_key(primary): 65_536}}

    clamped_cfg = resolve_effective_config(raw, primary)
    assert clamped_cfg.max_context_tokens == 65_536
    assert preflight_budget(clamped_cfg) == int(65_536 * 0.8)

    backup_cfg = resolve_effective_config(raw, backup)
    assert backup_cfg.max_context_tokens == 1_000_000


def test_terminal_code_is_stable() -> None:
    assert CONTEXT_OVERFLOW_TERMINAL_CODE == "context_overflow_after_compaction"


def test_presumed_overflow_matches_generic_400_at_high_occupancy() -> None:
    cfg = ContextPressureConfig(max_context_tokens=1_000)
    exc: Exception = _Generic400Error("The request contains invalid parameters.")
    assert is_presumed_overflow(exc, 900, cfg) is True
    assert is_presumed_overflow(exc, 100, cfg) is False


def test_presumed_overflow_rejects_non_400() -> None:
    class _E500Error(Exception):
        status_code = 500

    cfg = ContextPressureConfig(max_context_tokens=1_000)
    assert is_presumed_overflow(_E500Error("overloaded"), 999, cfg) is False


def test_presumed_overflow_rejects_explicit_overflow_signal() -> None:
    class _E400Error(Exception):
        status_code = 400

    cfg = ContextPressureConfig(max_context_tokens=1_000)
    exc: Exception = _E400Error("maximum context length exceeded")
    assert is_presumed_overflow(exc, 999, cfg) is False


def test_presumed_overflow_rejects_provider_stated_output_ceiling() -> None:
    """A model's own max_tokens ceiling has nothing to do with context size; compaction cannot cure it."""
    cfg = ContextPressureConfig(max_context_tokens=1_000)
    ceiling: Exception = _Generic400Error("Range of max_tokens should be [1, 8192]")
    assert is_presumed_overflow(ceiling, 999, cfg) is False


async def test_preflight_compact_sheds_without_llm() -> None:
    messages = _messages(6)
    before = estimate_request_tokens(messages)
    assert before > 0
    saved, strategy = await run_preflight_compact(messages)
    assert saved > 0
    assert strategy in ("context_preflight_compact", "context_preflight_truncation")
    after = estimate_request_tokens(messages)
    assert after < before
