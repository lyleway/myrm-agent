"""Acceptance verification and semantic completion judging helpers for Goal continuation.

[INPUT]
- .audit::build_judge_criteria (POS: semantic judge criteria prompt builder)
- .protocols::GoalProvider (POS: Goal provider protocol)
- .types::Goal, GoalStatus (POS: Goal model and lifecycle states)
- .verification.gatekeeper::VerificationGatekeeper (POS: programmatic acceptance verifier)
- langchain_core.messages::AIMessage, BaseMessage (POS: LangChain message types)

[OUTPUT]
- run_acceptance_verification / run_acceptance_verification_with_guidance: programmatic acceptance criteria check with retry circuit breaker
- extract_last_ai_response: extracts text blocks (skipping thinking blocks) from the latest AIMessage
- judge_completion: semantic completion judge with fail-open error handling

[POS]
Cohesive verification and semantic judging slice extracted from ``continuation.py`` so the guard-chain
orchestrator stays focused on control-flow sequencing.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from langchain_core.messages import AIMessage

from .audit import build_judge_criteria
from .types import Goal, GoalStatus

if TYPE_CHECKING:
    from langchain_core.messages import BaseMessage

    from .protocols import GoalProvider

logger = logging.getLogger(__name__)

_JUDGE_RESPONSE_MAX_CHARS = 4000
_DEFAULT_MAX_VERIFICATION_RETRIES = 3


async def run_acceptance_verification(
    goal_provider: GoalProvider,
    goal: Goal,
) -> bool:
    """Run VerificationGatekeeper if acceptance_criteria are configured.

    Returns True if no criteria or all passed, False if any failed.
    Persists per-criterion results via record_acceptance_results.
    When verification fails, increments verification_retries on the goal.
    When retries exceed the threshold, pauses the goal to prevent infinite loops.
    """
    passed, _ = await run_acceptance_verification_with_guidance(goal_provider, goal)
    return passed


async def run_acceptance_verification_with_guidance(
    goal_provider: GoalProvider,
    goal: Goal,
) -> tuple[bool, str | None]:
    """Run VerificationGatekeeper and return (passed, infra_guidance)."""
    if not goal.acceptance_criteria:
        return True, None

    max_retries = (
        goal.budget.max_verification_retries
        if goal.budget and goal.budget.max_verification_retries is not None
        else _DEFAULT_MAX_VERIFICATION_RETRIES
    )

    from .verification.gatekeeper import VerificationGatekeeper

    try:
        gatekeeper = VerificationGatekeeper(goal.acceptance_criteria)
        result = await gatekeeper.verify_all(goal_provider)
    except Exception:
        logger.exception("Goal %s: acceptance criteria verification crashed", goal.goal_id)
        updated = await goal_provider.increment_verification_retries(goal.goal_id)
        if updated.verification_retries >= max_retries:
            logger.warning(
                "Goal %s: verification crashed %d times (max=%d) — pausing to prevent infinite loop",
                goal.goal_id,
                updated.verification_retries,
                max_retries,
            )
            await goal_provider.update_status(goal.goal_id, GoalStatus.PAUSED)
        return False, None

    await goal_provider.record_acceptance_results(goal.goal_id, result.to_dicts())

    if result.passed:
        logger.info("Goal %s: acceptance criteria verification passed", goal.goal_id)
        return True, None

    updated_goal = await goal_provider.increment_verification_retries(goal.goal_id)
    new_retries = updated_goal.verification_retries

    if new_retries >= max_retries:
        logger.warning(
            "Goal %s: verification failed %d times (max=%d) — pausing to prevent infinite loop",
            goal.goal_id,
            new_retries,
            max_retries,
        )
        await goal_provider.update_status(goal.goal_id, GoalStatus.PAUSED)
        return False, result.infra_guidance

    logger.info(
        "Goal %s: verification failed (retry %d/%d, %d/%d passed)",
        goal.goal_id,
        new_retries,
        max_retries,
        len(result.per_criterion) - result.failed_count,
        len(result.per_criterion),
    )
    return False, result.infra_guidance


def extract_last_ai_response(messages: list[BaseMessage]) -> str:
    """Extract the last AI response text from collected messages."""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            content = msg.content
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts: list[str] = []
                for block in content:
                    if isinstance(block, str):
                        parts.append(block)
                    elif isinstance(block, dict) and block.get("type") != "thinking":
                        text = block.get("text", "")
                        if text:
                            parts.append(str(text))
                return "\n".join(parts)
    return ""


async def judge_completion(
    goal_provider: GoalProvider,
    goal: Goal,
    last_response: str,
    collected_messages: list[BaseMessage] | None = None,
) -> tuple[str | None, bool, bool]:
    """Run the semantic completion judge.

    Returns:
        (None, False, False)  — goal is complete (DONE).
        (str, False, True)    — goal needs WAIT (blocked / needs user input).
        (str, False, False)   — goal is NOT complete; the string is the judge's reason.
        (str, True, False)    — goal is NOT complete AND judge output was unparseable.
    """
    if not last_response.strip():
        return "", False, False

    criteria = build_judge_criteria(goal)
    if goal.subgoals:
        criteria += "\n\nCRITICAL - Newly Added Subgoals (Latest subgoals take absolute precedence):\n"
        for i, sg in enumerate(goal.subgoals):
            criteria += f"{i + 1}. {sg.get('text')} (Added at: {sg.get('created_at')})\n"

    content = last_response[:_JUDGE_RESPONSE_MAX_CHARS]

    try:
        result = await goal_provider.evaluate_semantic(criteria, content, context_messages=collected_messages)
        if result.passed:
            logger.info("Judge verdict: DONE for goal %s", goal.goal_id)
            return None, False, False
        wait = getattr(result, "wait", False)
        reason = result.reason or ""
        parse_failed = result.parse_failed
        logger.info(
            "Judge verdict: %s for goal %s (reason: %s, parse_failed: %s)",
            "WAIT" if wait else "CONTINUE",
            goal.goal_id,
            reason or "not complete",
            parse_failed,
        )
        return reason, parse_failed, wait
    except NotImplementedError:
        logger.debug("Judge skipped: evaluate_semantic not implemented")
        return "", False, False
    except Exception:
        logger.warning(
            "Judge error for goal %s — defaulting to continue (fail-open)",
            goal.goal_id,
            exc_info=True,
        )
        return "", False, False
