"""Preflight safety guard for context compactor.

Provides proactive verification before invoking LLM summarization / compaction,
preventing ContextLengthExceeded crashes caused by the compounding overhead of
large message histories, accumulated skill definitions, bound tool schemas, and
dynamic summary output headroom.

[INPUT]
- (none)

[OUTPUT]
- CompactorSafetyVerdict: Safety assessment result model
- CompactorPreflightFence: Preflight evaluation gate
- estimate_summary_output_margin(): Dynamic summary output headroom bounded by model window

[POS]
Preflight guard preventing compactor overflow crashes.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "CompactorPreflightFence",
    "CompactorSafetyVerdict",
    "estimate_summary_output_margin",
]

_SUMMARY_OUTPUT_RATIO = 0.20
_MIN_SUMMARY_OUTPUT_MARGIN = 2_000
_MAX_SUMMARY_OUTPUT_MARGIN = 12_000
_SMALL_WINDOW_OUTPUT_CAP_RATIO = 0.15
_MIN_SMALL_WINDOW_MARGIN = 512


def estimate_summary_output_margin(messages_tokens: int, max_context_tokens: int) -> int:
    """Estimate output headroom needed for a structured summary call.

    Mirrors ``summarizer/budget.py`` (20% of input clamped to [2000, 12000]) while
    bounding headroom to 15% of ``max_context_tokens`` so small windows (16K/32K/64K)
    are not devoured by a fixed ceiling.
    """
    if max_context_tokens <= 0 or messages_tokens <= 0:
        return 0
    raw = max(
        _MIN_SUMMARY_OUTPUT_MARGIN,
        min(int(messages_tokens * _SUMMARY_OUTPUT_RATIO), _MAX_SUMMARY_OUTPUT_MARGIN),
    )
    window_cap = max(_MIN_SMALL_WINDOW_MARGIN, int(max_context_tokens * _SMALL_WINDOW_OUTPUT_CAP_RATIO))
    return min(raw, window_cap)


@dataclass(frozen=True)
class CompactorSafetyVerdict:
    """Preflight safety evaluation verdict before context compaction."""

    is_safe: bool
    total_estimated_tokens: int
    max_context_tokens: int
    utilization_ratio: float
    action_recommended: str
    safe_input_budget: int = 0


class CompactorPreflightFence:
    """Fence verifying that the total compaction payload fits safely in model limits."""

    def __init__(self, safe_watermark_ratio: float = 0.85) -> None:
        self.safe_watermark_ratio = safe_watermark_ratio

    def evaluate_safety(
        self,
        messages_tokens: int,
        loaded_skills_tokens: int,
        prompt_overhead: int,
        max_context_tokens: int,
        *,
        output_margin_tokens: int = 0,
        tool_overhead_tokens: int = 0,
    ) -> CompactorSafetyVerdict:
        """Evaluate whether compaction request will exceed the physical context window.

        Args:
            messages_tokens: Estimated token size of the conversation history.
            loaded_skills_tokens: Estimated token size of resident skill definitions.
            prompt_overhead: Base summarization instructions and schema tokens.
            max_context_tokens: Physical maximum context window of the summarizer model.
            output_margin_tokens: Dynamic headroom reserved for generated summary output.
            tool_overhead_tokens: Tool schema overhead bound to the summarization call.

        Returns:
            CompactorSafetyVerdict with safety decision, recommended action, and safe input budget.
        """
        non_message_overhead = (
            max(0, loaded_skills_tokens)
            + max(0, prompt_overhead)
            + max(0, output_margin_tokens)
            + max(0, tool_overhead_tokens)
        )
        total = max(0, messages_tokens) + non_message_overhead
        ratio = (total / max_context_tokens) if max_context_tokens > 0 else 1.0
        safe_input_budget = max(0, int(max_context_tokens * self.safe_watermark_ratio) - non_message_overhead)

        if ratio <= self.safe_watermark_ratio:
            return CompactorSafetyVerdict(
                is_safe=True,
                total_estimated_tokens=total,
                max_context_tokens=max_context_tokens,
                utilization_ratio=ratio,
                action_recommended="proceed",
                safe_input_budget=safe_input_budget,
            )

        if ratio <= 1.0:
            return CompactorSafetyVerdict(
                is_safe=False,
                total_estimated_tokens=total,
                max_context_tokens=max_context_tokens,
                utilization_ratio=ratio,
                action_recommended="slice_history",
                safe_input_budget=safe_input_budget,
            )

        return CompactorSafetyVerdict(
            is_safe=False,
            total_estimated_tokens=total,
            max_context_tokens=max_context_tokens,
            utilization_ratio=ratio,
            action_recommended="emergency_trim",
            safe_input_budget=safe_input_budget,
        )
