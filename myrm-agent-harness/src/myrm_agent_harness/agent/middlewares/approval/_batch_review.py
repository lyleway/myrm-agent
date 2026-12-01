"""Batch review helpers — LLM review and runtime domain tracking.

[INPUT]
- agent.security.types::DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS, RecentToolCall, ReviewDecision, ReviewResult, SecurityReviewerProtocol (POS: Security type definitions — re-exported from core.security.types.)

[OUTPUT]
- register_security_reviewer: Register or unregister a Transcript Classifier.
- reset_runtime_domains: Reset runtime-approved domains.
- _run_llm_review: Put one call to the registered reviewer within a time budget; a review that fails, runs out of time, answers with anything but a ReviewResult or has no reviewer to ask is UNCERTAIN.
- _get_runtime_domains: Return session-scoped runtime-approved domains.
- _truncate_tool_args: Truncate large string values in tool arguments.

[POS]
Batch review helpers — LLM review and runtime domain tracking. The one place that decides what a reviewer that does not
answer means: UNCERTAIN, so every decision stage treats it as a verdict that needs a person and none of them has a
failure path of its own.
"""

from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar

from myrm_agent_harness.agent.security.types import (
    DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS,
    RecentToolCall,
    ReviewDecision,
    ReviewResult,
    SecurityReviewerProtocol,
)

logger = logging.getLogger(__name__)

# The reason is shown on the approval card, so it states the situation and carries no exception text.
_REVIEW_TIMED_OUT = ReviewResult(ReviewDecision.UNCERTAIN, "The security reviewer did not answer in time.")
_REVIEW_UNAVAILABLE = ReviewResult(ReviewDecision.UNCERTAIN, "The security reviewer is unavailable.")

__all__ = [
    "_get_runtime_domains",
    "_run_llm_review",
    "_truncate_tool_args",
    "register_security_reviewer",
    "reset_runtime_domains",
]

_runtime_allowed_domains: ContextVar[set[str]] = ContextVar("runtime_allowed_domains")

_security_reviewer: SecurityReviewerProtocol | None = None


def _truncate_tool_args(tool_input: dict[str, object], max_chars: int = 1000) -> dict[str, object]:
    """Truncate large string values in tool arguments to prevent prompt explosion."""
    result: dict[str, object] = {}
    for k, v in tool_input.items():
        if isinstance(v, str) and len(v) > max_chars:
            result[k] = v[:max_chars] + f"... [truncated {len(v) - max_chars} chars]"
        else:
            result[k] = v
    return result


def register_security_reviewer(reviewer: SecurityReviewerProtocol | None) -> None:
    """Register or unregister an LLM security reviewer for auto-mode.

    Called by the business layer during agent initialization. When None,
    the Transcript Classifier is disabled regardless of ``auto_mode_enabled``.
    """
    global _security_reviewer
    _security_reviewer = reviewer


async def _run_llm_review(
    command: str,
    workspace_root: str | None,
    intent_context: str | None = None,
    taint_labels: frozenset[str] | None = None,
    recent_tool_calls: tuple[RecentToolCall, ...] = (),
    model_id: str | None = None,
    trusted_domains: tuple[str, ...] = (),
    *,
    timeout_seconds: float = DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS,
) -> ReviewResult:
    """Put one call to the registered reviewer and return its verdict.

    A reviewer that raises, runs past ``timeout_seconds`` or returns anything but a ReviewResult has given no verdict,
    and no verdict is not an approval: the result is UNCERTAIN, which every stage hands to a person. So is the answer
    when no reviewer is registered, which the stages rule out before they ask. The caller passes the session's budget
    (``SecurityConfig.auto_review_timeout_seconds``); the reviewer owns neither a clock nor a fallback of its own.
    """
    reviewer = _security_reviewer
    if reviewer is None:
        return _REVIEW_UNAVAILABLE
    try:
        result = await asyncio.wait_for(
            reviewer.review(
                command,
                workspace_root=workspace_root,
                intent_context=intent_context,
                taint_labels=taint_labels,
                recent_tool_calls=recent_tool_calls,
                model_id=model_id,
                trusted_domains=trusted_domains,
            ),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        logger.warning("Security reviewer gave no verdict within %.1fs; treating it as UNCERTAIN", timeout_seconds)
        return _REVIEW_TIMED_OUT
    except Exception:
        logger.warning("Security reviewer failed; treating it as UNCERTAIN", exc_info=True)
        return _REVIEW_UNAVAILABLE
    if not isinstance(result, ReviewResult):
        logger.warning(
            "Security reviewer returned %s instead of a ReviewResult; treating it as UNCERTAIN",
            type(result).__name__,
        )
        return _REVIEW_UNAVAILABLE
    return result


def _get_runtime_domains() -> set[str]:
    """Return the session-scoped set of runtime-approved domains."""
    try:
        return _runtime_allowed_domains.get()
    except LookupError:
        domains: set[str] = set()
        _runtime_allowed_domains.set(domains)
        return domains


def reset_runtime_domains() -> None:
    """Reset runtime-approved domains (call at session start)."""
    _runtime_allowed_domains.set(set())
