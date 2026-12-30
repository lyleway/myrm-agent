"""Pre-send cumulative context pressure gate (deterministic, no LLM calls).

Runs before each model request: estimates the full cumulative request size
(messages + bound-tool overhead, aligned with the provider prompt tokens when
available) and deterministically sheds load when it crosses the preflight
budget. Never calls the LLM itself, so the gate cannot explode on its own.

Also hosts the presumed-overflow helper: a generic HTTP 400 that carries no
overflow signal is treated as a presumed overflow exactly once when occupancy
is high, instead of looping forever or dying immediately.

[INPUT]
- core.config.model_identity::DEFAULT_MAX_CONTEXT_TOKENS / ResolvedModelMetadata (POS: fallback context window SSOT and immutable model identity)
- agent.context_management.infra.runtime_window_clamp::apply_runtime_window_clamp (POS: run-scoped route-specific downward window clamp)
- utils.token_estimation::estimate_context_tokens (POS: Token estimation infrastructure)
- agent._internals.agent_recovery::emergency_compact/truncate_oldest_rounds
  (POS: Agent recovery strategies — context overflow, LLM failover, structured error context)
- toolkits.llms.errors.classifier::classify_failover_reason (POS: LLM error classifier for failover decisions)
- toolkits.llms.errors.error_types::FailoverReason (POS: Three-layer error classification system)
- toolkits.llms.errors.output_limit::parse_output_limit (POS: output limit a provider printed in a rejection)
- toolkits.llms.utils.model_utils::get_model_context_limit / get_model_output_ceiling (POS: Stateless utilities for inspecting LLM model properties)

[OUTPUT]
- ContextPressureConfig: resolved preflight budget for one session
- resolve_effective_config: field-by-field merge of mapping overrides, run-scoped clamp, model window, and SSOT default
- effective_reserve_tokens: effective reserve with 15% proportional fallback for small windows
- estimate_request_tokens: cumulative request size for gate decisions
- preflight_budget: effective send budget from config
- run_preflight_compact: deterministic Tier2 -> Tier3 load shedding
- is_presumed_overflow: high-occupancy generic-400 detector (provider-stated output ceilings excluded)
- CONTEXT_OVERFLOW_TERMINAL_CODE: unified terminal code for UI triage

[POS]
Deterministic send-gate owned by the streaming recovery layer. The heavy
summarization path stays in StreamRecoveryMixin._handle_overflow; this module
only decides *when* to shed load and performs the zero-LLM-cost tiers.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
    apply_runtime_window_clamp,
)
from myrm_agent_harness.core.config.model_identity import (
    DEFAULT_MAX_CONTEXT_TOKENS,
    ResolvedModelMetadata,
)
from myrm_agent_harness.toolkits.llms.errors.classifier import classify_failover_reason
from myrm_agent_harness.toolkits.llms.errors.error_types import FailoverReason
from myrm_agent_harness.toolkits.llms.errors.normalize import normalize_provider_error
from myrm_agent_harness.toolkits.llms.errors.output_limit import parse_output_limit
from myrm_agent_harness.toolkits.llms.utils.model_utils import (
    get_model_context_limit,
    get_model_output_ceiling,
)
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.token_estimation import estimate_context_tokens

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import BaseMessage

logger = get_agent_logger(__name__)

CONTEXT_OVERFLOW_TERMINAL_CODE = "context_overflow_after_compaction"

DEFAULT_PREFLIGHT_RATIO = 0.8
DEFAULT_RESERVE_TOKENS = 20_000
DEFAULT_PROPORTIONAL_RESERVE_RATIO = 0.15
DEFAULT_PRESUMED_RATIO = 0.85
DEFAULT_MAX_PREFLIGHT_STREAK = 3


def _parse_int(value: object, *, min_value: int = 1) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= min_value else None
    if isinstance(value, (float, str)):
        try:
            parsed = int(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return parsed if parsed >= min_value else None
    return None


def _parse_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _resolve_model_output_ceiling(llm: BaseChatModel | None) -> int | None:
    """Best-effort output ceiling of *llm* for reserve sizing (explicit overrides beat static catalog)."""
    if llm is None:
        return None
    resolved_meta = getattr(llm, "resolved_metadata", None)
    if isinstance(resolved_meta, ResolvedModelMetadata) and (
        meta_ceiling := _parse_int(resolved_meta.max_output_tokens)
    ) is not None:
        return meta_ceiling
    if (explicit := _parse_int(getattr(llm, "max_output_tokens", None))) is not None:
        return explicit
    if isinstance(resolved_meta, ResolvedModelMetadata) and resolved_meta.identity is not None:
        provider = resolved_meta.identity.provider_id or None
        for candidate in (resolved_meta.identity.qualified_id, resolved_meta.identity.raw_model):
            if candidate and (ceiling := get_model_output_ceiling(candidate, provider)) is not None:
                return ceiling
    for attr in ("model_name", "model"):
        name = getattr(llm, attr, None)
        if isinstance(name, str) and name and (ceiling := get_model_output_ceiling(name)) is not None:
            return ceiling
    return None


@dataclass(frozen=True, slots=True)
class ContextPressureConfig:
    """Resolved preflight budget for one session.

    Merges partial ``context_pressure_config`` overrides with the active model
    window and SSOT defaults without shadowing the model's context window.
    """

    max_context_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS
    preflight_ratio: float = DEFAULT_PREFLIGHT_RATIO
    reserve_tokens: int = DEFAULT_RESERVE_TOKENS
    presumed_ratio: float = DEFAULT_PRESUMED_RATIO
    max_preflight_streak: int = DEFAULT_MAX_PREFLIGHT_STREAK
    reserve_tokens_explicit: bool = False
    output_ceiling_tokens: int | None = None

    @staticmethod
    def resolve(raw: Mapping[str, object] | None) -> ContextPressureConfig:
        """Resolve config from the merged run context mapping (standalone, without LLM)."""
        return resolve_effective_config(raw, None)


@dataclass(slots=True)
class PreflightStreak:
    """Tracks consecutive preflight-triggered turns for rapid-refill cutoff."""

    streak: int = 0
    guarded_turns: int = 0


def resolve_effective_config(
    raw: Mapping[str, object] | None,
    llm: BaseChatModel | None,
) -> ContextPressureConfig:
    """Merge explicit field overrides with model window, run-scoped clamp, and SSOT default."""
    mapping: Mapping[str, object] = {}
    if isinstance(raw, Mapping) and isinstance(raw.get("context_pressure_config"), Mapping):
        mapping = raw["context_pressure_config"]

    explicit_max_ctx = _parse_int(mapping.get("max_context_tokens"))
    model_window: int | None = None
    if llm is not None:
        try:
            model_window = _parse_int(get_model_context_limit(llm))
        except Exception:
            model_window = None
    context_window = _parse_int(raw.get("max_context_tokens")) if isinstance(raw, Mapping) else None

    max_ctx = (
        explicit_max_ctx
        if explicit_max_ctx is not None
        else (model_window if model_window is not None else (context_window or DEFAULT_MAX_CONTEXT_TOKENS))
    )
    max_ctx = apply_runtime_window_clamp(max_ctx, raw, llm)

    raw_ratio = _parse_float(mapping.get("preflight_ratio"))
    ratio = min(max(raw_ratio if raw_ratio is not None else DEFAULT_PREFLIGHT_RATIO, 0.1), 0.95)
    parsed_reserve = _parse_int(mapping.get("reserve_tokens"), min_value=0)
    raw_presumed = _parse_float(mapping.get("presumed_ratio"))
    presumed = min(max(raw_presumed if raw_presumed is not None else DEFAULT_PRESUMED_RATIO, ratio), 0.99)
    streak = _parse_int(mapping.get("max_preflight_streak")) or DEFAULT_MAX_PREFLIGHT_STREAK

    return ContextPressureConfig(
        max_context_tokens=max_ctx,
        preflight_ratio=ratio,
        reserve_tokens=parsed_reserve if parsed_reserve is not None else DEFAULT_RESERVE_TOKENS,
        presumed_ratio=presumed,
        max_preflight_streak=streak,
        reserve_tokens_explicit=parsed_reserve is not None,
        output_ceiling_tokens=_resolve_model_output_ceiling(llm),
    )


def effective_reserve_tokens(config: ContextPressureConfig) -> int:
    """Resolve the effective completion reserve for ``preflight_budget``.

    Explicit valid reserves (``< max_context_tokens``) are honored verbatim.
    Defaulted reserves are bounded by the model's known output ceiling when
    available, and switch to a 15% proportional reserve whenever the fixed
    default would devour a small window (e.g., 16K/32K/64K models).
    """
    max_ctx = config.max_context_tokens
    proportional = max(1, int(max_ctx * DEFAULT_PROPORTIONAL_RESERVE_RATIO))
    reserve = max(0, config.reserve_tokens)
    if config.reserve_tokens_explicit:
        return proportional if reserve >= max_ctx else reserve

    effective = reserve
    if config.output_ceiling_tokens is not None and config.output_ceiling_tokens > 0:
        effective = min(effective, config.output_ceiling_tokens)

    if effective >= max_ctx - proportional or effective > proportional:
        return proportional
    return effective


def last_provider_prompt_tokens() -> int | None:
    """Best-effort per-call prompt size from the previous turn for max() alignment."""
    try:
        from myrm_agent_harness.utils.token_economics.tracker import get_token_tracker

        tracker = get_token_tracker()
        last_call = getattr(getattr(tracker, "usage", None), "last_call", None)
        prompt = getattr(last_call, "prompt_tokens", 0) or 0
        return prompt if prompt > 0 else None
    except Exception:
        return None


def estimate_request_tokens(
    messages: list[BaseMessage],
    *,
    bound_tool_overhead_tokens: int = 0,
    last_provider_prompt_tokens: int | None = None,
) -> int:
    """Estimate the full cumulative request size for gate decisions."""
    return estimate_context_tokens(
        messages,
        bound_tool_overhead_tokens=bound_tool_overhead_tokens,
        last_provider_prompt_tokens=last_provider_prompt_tokens,
    )


def preflight_budget(config: ContextPressureConfig) -> int:
    """Effective send budget: the stricter of ratio gate and effective reserve gate."""
    by_ratio = int(config.max_context_tokens * config.preflight_ratio)
    by_reserve = config.max_context_tokens - effective_reserve_tokens(config)
    return max(1_000, min(by_ratio, by_reserve))


def presumed_budget(config: ContextPressureConfig) -> int:
    """Occupancy floor above which a generic 400 is presumed overflow."""
    return int(config.max_context_tokens * config.presumed_ratio)


async def run_preflight_compact(messages: list[BaseMessage]) -> tuple[int, str]:
    """Deterministically shed load in place without any LLM call.

    Tier2 (emergency tool-result prune) first, Tier3 (oldest-round truncation)
    as fallback. Both helpers are tool-pair safe. Returns freed tokens and
    the strategy name for recovery events.
    """
    from myrm_agent_harness.agent._internals.agent_recovery import (
        emergency_compact as _emergency_compact,
    )
    from myrm_agent_harness.agent._internals.agent_recovery import (
        truncate_oldest_rounds as _truncate_oldest_rounds,
    )

    try:
        saved = await _emergency_compact(messages)
    except Exception as exc:
        logger.warning(" Preflight Tier2 emergency compact failed: %s", exc)
        saved = 0
    if saved > 0:
        return saved, "context_preflight_compact"
    try:
        saved = _truncate_oldest_rounds(messages)
    except Exception as exc:
        logger.warning(" Preflight Tier3 truncation failed: %s", exc)
        saved = 0
    return saved, "context_preflight_truncation"


def is_presumed_overflow(
    exc: Exception,
    request_tokens: int,
    config: ContextPressureConfig,
) -> bool:
    """Detect high-occupancy generic 400s worth one presumed-overflow retry.

    Only matches when the classifier lands on FORMAT_ERROR with an HTTP 400
    status (i.e. the provider gave no usable overflow signal) *and* the
    cumulative request already sits above the presumed budget. A 400 that
    states the model's own output ceiling is excluded: it is unrelated to
    context size, so compaction cannot cure it. Anything else keeps the
    fast-fail behavior to avoid retry loops.
    """
    if classify_failover_reason(exc) != FailoverReason.FORMAT_ERROR:
        return False
    if normalize_provider_error(exc).status_code != 400:
        return False
    limit = parse_output_limit(exc)
    if limit is not None and limit.model_cap:
        return False
    return request_tokens >= presumed_budget(config)


class _PreflightStats(Protocol):
    compression_exhausted: bool


class _PreflightContext(Protocol):
    agent_input: object
    merged_context: object
    llm: BaseChatModel | None
    stats: _PreflightStats


class PreflightGateMixin:
    """Pre-send gate + presumed-overflow recovery for StreamExecutor.

    Mixed in via multiple inheritance; accesses host attributes
    (``_ctx``, ``streaming_final_answer``, ``_preflight_streak``,
    ``_presumed_overflow_used``) and the host ``_emit_recovery_event``.
    Keeps the executor file from growing past its budget.
    """

    _ctx: _PreflightContext
    streaming_final_answer: bool
    _preflight_streak: PreflightStreak
    _presumed_overflow_used: bool

    if TYPE_CHECKING:
        # Bound at runtime via StreamRecoveryMixin in the MRO. Declared only
        # for type checking; never define a runtime stub here or it would
        # shadow the real emitter.
        async def _emit_recovery_event(self, step_key: str, **extra: object) -> None: ...

    async def _run_preflight_pressure_gate(self) -> None:
        """Cumulative pre-send gate: shed load before the provider sees it.

        Deterministic only (emergency prune, then oldest-round truncation),
        so the gate itself can never explode. Fail-open: when shedding frees
        nothing repeatedly, marks ``compression_exhausted`` and still sends
        once instead of looping.
        """
        from langgraph.types import Command

        ctx = self._ctx
        if isinstance(ctx.agent_input, Command) or not isinstance(ctx.agent_input, dict):
            return
        raw_messages = ctx.agent_input.get("messages", [])
        messages: list[BaseMessage] = raw_messages if isinstance(raw_messages, list) else []
        if not messages:
            self._preflight_streak.streak = 0
            return
        raw_merged = getattr(ctx, "merged_context", None)
        merged = raw_merged if isinstance(raw_merged, dict) else None
        config = resolve_effective_config(merged, getattr(ctx, "llm", None))
        tool_overhead = _parse_int(merged.get("bound_tool_overhead_tokens"), min_value=0) if merged else None
        request_tokens = estimate_request_tokens(
            messages,
            bound_tool_overhead_tokens=tool_overhead or 0,
            last_provider_prompt_tokens=last_provider_prompt_tokens(),
        )
        if request_tokens < preflight_budget(config):
            self._preflight_streak.streak = 0
            return
        if self._preflight_streak.streak >= config.max_preflight_streak:
            ctx.stats.compression_exhausted = True
            logger.warning(
                " Preflight rapid-refill breaker tripped after %d guarded turns",
                self._preflight_streak.streak,
            )
            await self._emit_recovery_event(
                "context_preflight_exhausted",
                restart=False,
                terminal_code=CONTEXT_OVERFLOW_TERMINAL_CODE,
                request_tokens=request_tokens,
            )
            return
        saved, strategy = await run_preflight_compact(messages)
        self._preflight_streak.streak += 1
        self._preflight_streak.guarded_turns += 1
        if saved <= 0 and self._preflight_streak.streak >= config.max_preflight_streak:
            ctx.stats.compression_exhausted = True
        logger.warning(
            " Preflight pressure gate stage %d: freed %d tokens (request=%d)",
            self._preflight_streak.streak,
            saved,
            request_tokens,
        )
        await self._emit_recovery_event(
            strategy,
            restart=True,
            freed_tokens=saved,
            request_tokens=request_tokens,
        )

    async def _handle_presumed_overflow(self, exc: Exception) -> bool:
        """Single presumed-overflow retry for high-occupancy generic 400s.

        The provider gave no usable overflow signal (classifier: FORMAT_ERROR
        + HTTP 400) but the cumulative request already sits above the presumed
        budget. Sheds load deterministically exactly once; anything else keeps
        the fast-fail behavior to avoid retry loops.
        """
        from langgraph.types import Command

        if self._presumed_overflow_used:
            return False
        ctx = self._ctx
        if isinstance(ctx.agent_input, Command) or not isinstance(ctx.agent_input, dict):
            return False
        raw_messages = ctx.agent_input.get("messages", [])
        messages: list[BaseMessage] = raw_messages if isinstance(raw_messages, list) else []
        if not messages:
            return False
        raw_merged = getattr(ctx, "merged_context", None)
        merged = raw_merged if isinstance(raw_merged, dict) else None
        config = resolve_effective_config(merged, getattr(ctx, "llm", None))
        tool_overhead = _parse_int(merged.get("bound_tool_overhead_tokens"), min_value=0) if merged else None
        request_tokens = estimate_request_tokens(
            messages,
            bound_tool_overhead_tokens=tool_overhead or 0,
            last_provider_prompt_tokens=last_provider_prompt_tokens(),
        )
        if not is_presumed_overflow(exc, request_tokens, config):
            return False
        self._presumed_overflow_used = True
        saved, strategy = await run_preflight_compact(messages)
        if saved <= 0:
            ctx.stats.compression_exhausted = True
            logger.warning(
                " Presumed overflow shed nothing (request=%d) — failing fast",
                request_tokens,
            )
            await self._emit_recovery_event(
                "context_presumed_overflow_exhausted",
                restart=False,
                terminal_code=CONTEXT_OVERFLOW_TERMINAL_CODE,
                request_tokens=request_tokens,
            )
            return False
        logger.warning(
            " Presumed overflow recovered: freed %d tokens (request=%d), retrying",
            saved,
            request_tokens,
        )
        await self._emit_recovery_event(
            "context_presumed_overflow",
            restart=True,
            freed_tokens=saved,
            request_tokens=request_tokens,
            strategy=strategy,
        )
        self.streaming_final_answer = False
        return True


__all__ = [
    "CONTEXT_OVERFLOW_TERMINAL_CODE",
    "DEFAULT_MAX_CONTEXT_TOKENS",
    "DEFAULT_PROPORTIONAL_RESERVE_RATIO",
    "ContextPressureConfig",
    "PreflightGateMixin",
    "PreflightStreak",
    "effective_reserve_tokens",
    "estimate_request_tokens",
    "is_presumed_overflow",
    "last_provider_prompt_tokens",
    "preflight_budget",
    "presumed_budget",
    "resolve_effective_config",
    "run_preflight_compact",
]
