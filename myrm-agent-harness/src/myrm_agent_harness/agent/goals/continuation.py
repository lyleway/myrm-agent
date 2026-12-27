"""Continuation guard chain for Goal engine.

[INPUT]
- .protocols::GoalProvider (POS: Goal provider protocol)
- .audit::build_continuation_prompt, build_wrapup_prompt (POS: Prompt builders)
- .continuation_checkpoint::check_todo_checkpoint (POS: Per-todo checkpoint detection)
- .continuation_drift::check_goal_drift (POS: Goal drift detection for continuation guard chain)
- .continuation_verification::extract_last_ai_response, judge_completion, run_acceptance_verification_with_guidance (POS: Programmatic acceptance verification and semantic completion judging)
- .invariant_snapshot::ProtectedFileViolation, verify_protected_integrity (POS: Post-hoc tamper detection)
- .types::ContinuationDecision, GoalStatus (POS: Guard chain result)
- langchain_core.messages::HumanMessage (POS: Message types)
- utils.runtime.cancellation::CancellationToken (POS: Cancellation state)
- utils.runtime.steering::SteeringToken (POS: Steering state)
- middlewares.tooling.tool_interceptor_middleware::get_loop_guard (POS: LoopGuard accessor)

[OUTPUT]
- check_continuation: Evaluates the guard chain, returns ContinuationDecision.

[POS]
Core logic for determining if a goal should automatically continue to the next turn.
Evaluates budget, suppression, cancellation, steering, convergence, loop restart,
goal drift detection, sandbox boundary HITL, per-todo checkpoint, semantic completion,
and protected file integrity (InvariantSnapshot tamper detection).
Returns a structured ContinuationDecision with verdict/reason for downstream consumers.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from langchain_core.messages import HumanMessage

from .audit import build_continuation_prompt, build_wrapup_prompt
from .continuation_checkpoint import (
    check_todo_checkpoint as _check_todo_checkpoint,
)
from .continuation_drift import _DRIFT_CHECK_INTERVAL
from .continuation_drift import check_goal_drift as _check_goal_drift
from .continuation_git_drift import (
    check_git_drift_and_rebase as _check_git_drift_and_rebase,
)
from .continuation_verification import (
    extract_last_ai_response as _extract_last_ai_response,
)
from .continuation_verification import (
    judge_completion as _judge_completion,
)
from .continuation_verification import (
    run_acceptance_verification_with_guidance as _run_acceptance_verification_with_guidance,
)
from .finalizer import finalize_goal_complete, resolve_deferred_tool_completion
from .goal_prompt_prefixes import GOAL_WRAPUP_PREFIX
from .invariant_snapshot import ProtectedFileViolation, verify_protected_integrity
from .types import ContinuationDecision, Goal, GoalStatus

if TYPE_CHECKING:
    from langchain_core.messages import BaseMessage

    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken
    from myrm_agent_harness.utils.runtime.steering import SteeringToken

    from .protocols import GoalProvider

logger = logging.getLogger(__name__)

_JUDGE_SKIP_INITIAL_TURNS = 2

_MAX_CONSECUTIVE_JUDGE_PARSE_FAILURES = 3

_WRAPUP_SENTINEL = GOAL_WRAPUP_PREFIX

_WAIT_TIMEOUT_PAUSE_REASON = "Wait timeout exceeded — goal paused"


def _is_wait_expired(goal: Goal) -> bool:
    started_raw = goal.metadata.get("wait_started_at")
    max_seconds_raw = goal.metadata.get("wait_max_seconds")
    if not isinstance(started_raw, str) or not isinstance(max_seconds_raw, int):
        return False
    try:
        started = datetime.fromisoformat(started_raw)
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        elapsed = (datetime.now(UTC) - started).total_seconds()
        return elapsed >= max_seconds_raw
    except (TypeError, ValueError):
        return False


def _wrapup_already_injected(messages: list[BaseMessage]) -> bool:
    """Check if the wrap-up prompt was already injected in a previous turn."""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            content = msg.content if isinstance(msg.content, str) else ""
            return content.startswith(_WRAPUP_SENTINEL)
    return False


def _check_protected_integrity(goal_id: str) -> list[ProtectedFileViolation]:
    """Verify protected files were not tampered with via bash bypass."""
    return verify_protected_integrity(goal_id)


def _make_tamper_decision(goal: Goal, violations: list[ProtectedFileViolation]) -> ContinuationDecision:
    """Build a 'continue' decision with tamper violation details for the agent to fix."""
    detail = ", ".join(f"{v.path} ({v.kind})" for v in violations)
    msg = (
        f"BLOCKED: {len(violations)} protected file(s) were tampered with during this Goal.\n"
        f"Violations: {detail}\n"
        f"You MUST restore these files before the Goal can be marked complete."
    )
    return ContinuationDecision(
        should_continue=True,
        verdict="continue",  # type: ignore[arg-type]
        reason=f"Protected file tamper detected: {detail}",
        turns_used=goal.turns_used,
        max_turns=goal.budget.max_turns if goal.budget else None,
        message=msg,
    )


def _make_decision(
    verdict: str,
    reason: str,
    goal: Goal | None = None,
    message: str = "",
) -> ContinuationDecision:
    """Build a ContinuationDecision with optional goal metrics."""
    return ContinuationDecision(
        should_continue=(verdict == "continue"),
        verdict=verdict,  # type: ignore[arg-type]
        reason=reason,
        turns_used=goal.turns_used if goal else None,
        max_turns=goal.budget.max_turns if goal and goal.budget else None,
        message=message,
    )


async def _maybe_auto_enter_wait_for_background_bash(
    goal_provider: GoalProvider,
    goal: Goal,
) -> ContinuationDecision | None:
    """Park the goal when a whitelisted background bash job was spawned this turn."""
    if not hasattr(goal_provider, "enter_wait"):
        return None

    from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import (
        get_loop_guard,
    )

    from .wait_background_bash import (
        WAIT_ON_BACKGROUND_JOB_ID_KEY,
        find_latest_background_spawn_in_window,
    )

    spawn = find_latest_background_spawn_in_window(get_loop_guard().recorded_calls())
    if spawn is None:
        return None

    existing_job_id = goal.metadata.get(WAIT_ON_BACKGROUND_JOB_ID_KEY)
    if existing_job_id is not None and str(existing_job_id) == spawn.job_id:
        return None

    reason = f"Waiting for background job {spawn.job_id}"
    await goal_provider.enter_wait(goal.goal_id, reason=reason)
    await goal_provider.update_metadata(
        goal.goal_id,
        {WAIT_ON_BACKGROUND_JOB_ID_KEY: spawn.job_id},
    )
    refreshed = await goal_provider.get_goal(goal.goal_id)
    target = refreshed or goal
    logger.info(
        "Goal %s auto-entered WAIT for background job_id=%s pid=%s",
        goal.goal_id,
        spawn.job_id,
        spawn.pid,
    )
    return _make_decision("wait", reason, target)


async def check_continuation(
    goal_provider: GoalProvider | None,
    session_id: str,
    cancel_token: CancellationToken | None,
    steering_token: SteeringToken | None,
    collected_messages: list[BaseMessage],
    tools_called_this_turn: bool,
    net_tokens_this_turn: int,
    cost_this_turn: float,
    time_this_turn_seconds: int,
    *,
    segment_round_capped: bool = False,
) -> ContinuationDecision:
    """Evaluate the 7-step guard chain for goal continuation.

    Returns a ContinuationDecision with structured verdict and reason.
    When continuing, injects the continuation prompt into collected_messages.
    """
    # 1. Goal provider exists?
    if not goal_provider:
        return _make_decision("no_goal", "No goal provider configured")

    # 2. Active goal exists?
    goal = await goal_provider.get_active_goal(session_id)
    if not goal:
        latest = await goal_provider.get_latest_goal(session_id)
        if latest and latest.status == GoalStatus.WAIT:
            if _is_wait_expired(latest):
                await goal_provider.update_status(latest.goal_id, GoalStatus.PAUSED)
                await goal_provider.update_metadata(
                    latest.goal_id,
                    {"pause_reason": _WAIT_TIMEOUT_PAUSE_REASON},
                )
                return _make_decision(
                    "suppressed",
                    _WAIT_TIMEOUT_PAUSE_REASON,
                    latest,
                )
            wait_reason = str(latest.metadata.get("wait_reason") or "Waiting for external process")
            return _make_decision("wait", wait_reason, latest)

        deferred = await resolve_deferred_tool_completion(goal_provider, session_id)
        if deferred is not None:
            return deferred

        return _make_decision("no_goal", "No active goal for session")

    await goal_provider.account_usage(
        goal.goal_id,
        token_delta=max(0, net_tokens_this_turn),
        cost_delta=max(0.0, cost_this_turn),
        time_delta_seconds=max(0, time_this_turn_seconds),
        turn_delta=1,
    )

    # Refresh goal state after accounting
    goal = await goal_provider.get_goal(goal.goal_id)
    if not goal:
        return _make_decision("no_goal", "Goal disappeared after accounting")

    logger.info(
        "Goal %s: status=%s, turn=%d after accounting",
        goal.goal_id,
        goal.status.value,
        goal.turns_used,
    )

    # Track no-progress streak for convergence detection
    if not tools_called_this_turn:
        await goal_provider.suppress_continuation(session_id)
    goal = await goal_provider.record_progress(goal.goal_id, made_progress=tools_called_this_turn)

    if goal.status == GoalStatus.ACTIVE and tools_called_this_turn:
        auto_wait = await _maybe_auto_enter_wait_for_background_bash(
            goal_provider,
            goal,
        )
        if auto_wait is not None:
            return auto_wait

    # 3. Cancelled?
    if cancel_token and cancel_token.is_cancelled:
        logger.info("Goal %s stopped: cancelled by user", goal.goal_id)
        await goal_provider.update_status(goal.goal_id, GoalStatus.PAUSED)
        return _make_decision("cancelled", "Cancelled by user", goal)

    # 4. Pending steering messages?
    if steering_token and steering_token.has_pending:
        logger.info("Goal %s stopped: pending steering messages", goal.goal_id)
        return _make_decision("steering", "Pending steering messages", goal)

    # 4.5. Segment exhausted its round budget and already delivered its closing reply.
    if segment_round_capped:
        logger.warning("Goal %s stopped: segment reached round budget", goal.goal_id)
        await goal_provider.update_status(goal.goal_id, GoalStatus.BUDGET_LIMITED)
        refreshed = await goal_provider.get_goal(goal.goal_id)
        return _make_decision("budget", "Round budget exhausted for segment", refreshed or goal)

    # 5. Budget exhausted? (account_usage already transitions to BUDGET_LIMITED)
    if goal.status == GoalStatus.BUDGET_LIMITED:
        if _wrapup_already_injected(collected_messages):
            logger.warning("Goal %s stopped: budget limited (wrap-up complete)", goal.goal_id)
            return _make_decision("budget", "Budget exhausted", goal)

        # Grant one wrap-up turn: inject a summary prompt so the LLM
        # can produce a graceful conclusion instead of stopping mid-sentence.
        wrapup_text = build_wrapup_prompt(goal)
        collected_messages.append(HumanMessage(content=wrapup_text, name="developer"))
        logger.info(
            "Goal %s: injecting wrap-up prompt for graceful budget conclusion",
            goal.goal_id,
        )
        return _make_decision(
            "continue",
            "Budget exhausted — wrap-up turn granted",
            goal,
            message=wrapup_text,
        )

    # 6. Convergence detection + suppression (zero tool calls)
    is_suppressed = await goal_provider.is_continuation_suppressed(session_id)

    if is_suppressed:
        convergence_window = goal.budget.convergence_window if goal.budget else None

        # 6a. Convergence reached: no progress for K consecutive turns → COMPLETE
        if convergence_window and goal.no_progress_streak >= convergence_window:
            violations = _check_protected_integrity(goal.goal_id)
            if violations:
                logger.warning(
                    "Goal %s convergence blocked: %d protected file violation(s)",
                    goal.goal_id,
                    len(violations),
                )
                await goal_provider.reset_suppression(session_id)
                return _make_tamper_decision(goal, violations)

            logger.info(
                "Goal %s completed by convergence (streak=%d, window=%d)",
                goal.goal_id,
                goal.no_progress_streak,
                convergence_window,
            )
            await finalize_goal_complete(goal_provider, goal, source="convergence")
            await goal_provider.reset_suppression(session_id)
            return _make_decision(
                "convergence",
                f"No new progress for {goal.no_progress_streak} consecutive turns — convergence reached",
                goal,
            )

        # 6b. Loop-on-pause: restart with fresh context instead of staying PAUSED
        loop_on_pause = goal.budget.loop_on_pause if goal.budget else False
        max_restarts = goal.budget.max_loop_restarts if goal.budget else 10
        if loop_on_pause and goal.loop_restarts < max_restarts:
            goal = await goal_provider.record_loop_restart(goal.goal_id)
            logger.info(
                "Goal %s: loop restart %d/%d (no tool calls, restarting with fresh context)",
                goal.goal_id,
                goal.loop_restarts,
                max_restarts,
            )
            await goal_provider.reset_suppression(session_id)
            return _make_decision(
                "loop_restart",
                f"Loop restart {goal.loop_restarts}/{max_restarts} — restarting with fresh context",
                goal,
            )

        # 6c. Standard suppression: pause the goal
        logger.warning("Goal %s stopped: suppressed (zero progress)", goal.goal_id)
        await goal_provider.update_status(goal.goal_id, GoalStatus.PAUSED)
        await goal_provider.reset_suppression(session_id)
        return _make_decision("suppressed", "No tool calls — paused to prevent spinning", goal)

    # 6.5a Sandbox boundary escalation: PAUSE goal if LoopGuard flagged permission probing
    from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import (
        get_loop_guard as _get_lg,
    )

    _lg = _get_lg()
    if _lg.sandbox_boundary_triggered:
        logger.warning("Goal %s paused: sandbox boundary violation detected", goal.goal_id)
        await goal_provider.update_status(goal.goal_id, GoalStatus.PAUSED)
        await goal_provider.update_metadata(
            goal.goal_id,
            {"pause_reason": "Sandbox boundary violation — repeated permission denied"},
        )
        return _make_decision(
            "drift_pause",
            "Sandbox boundary violation — goal paused for human review",
            goal,
        )

    # 6.5b Goal drift detection (skip first few turns; only when tools were called)
    if goal.turns_used >= _DRIFT_CHECK_INTERVAL and tools_called_this_turn:
        drift_decision = await _check_goal_drift(goal_provider, goal, collected_messages)
        if drift_decision is not None:
            return drift_decision

    # 6.5c Per-todo checkpoint: PAUSE when new todos completed (opt-in)
    if tools_called_this_turn:
        checkpoint_decision = await _check_todo_checkpoint(goal_provider, goal)
        if checkpoint_decision is not None:
            return checkpoint_decision

    # 6.5d Long-running baseline drift detection & safe rebase gate
    if tools_called_this_turn:
        drift_rebase_decision = await _check_git_drift_and_rebase(goal_provider, goal)
        if drift_rebase_decision is not None:
            return drift_rebase_decision

    # 6.5e Fast-path: Instant physical verification short-circuit for early completion
    # If acceptance criteria are configured, tools were executed, and physical verification passes 100%,
    # complete immediately without waiting for _JUDGE_SKIP_INITIAL_TURNS or burning redundant LLM turns.
    if goal.acceptance_criteria and tools_called_this_turn:
        verification_passed, _ = await _run_acceptance_verification_with_guidance(goal_provider, goal)
        if verification_passed:
            violations = _check_protected_integrity(goal.goal_id)
            if violations:
                logger.warning(
                    "Goal %s fast-path completion blocked: %d protected file violation(s)",
                    goal.goal_id,
                    len(violations),
                )
                return _make_tamper_decision(goal, violations)

            logger.info(
                "Goal %s completed via fast-path physical verification short-circuit",
                goal.goal_id,
            )
            await finalize_goal_complete(goal_provider, goal, source="physical_short_circuit")
            return _make_decision("done", "Physical acceptance criteria 100% passed (fast-path)", goal)

    # 7. Semantic completion judge (skip first N turns if no acceptance criteria short-circuit)
    last_judge_reason: str | None = None
    if goal.turns_used >= _JUDGE_SKIP_INITIAL_TURNS and tools_called_this_turn:
        last_response = _extract_last_ai_response(collected_messages)
        judge_reason, parse_failed, judge_wait = await _judge_completion(
            goal_provider, goal, last_response, collected_messages
        )

        # 7a. Judge says blocked / needs user input → transition to WAIT
        if judge_wait and not parse_failed:
            logger.info(
                "Goal %s entering WAIT: judge detected blocked/needs-input (reason: %s)",
                goal.goal_id,
                judge_reason,
            )
            if hasattr(goal_provider, "enter_wait"):
                await goal_provider.enter_wait(goal.goal_id, reason=judge_reason or "Blocked — needs user input")
            else:
                await goal_provider.update_status(goal.goal_id, GoalStatus.WAIT)
            return _make_decision(
                "wait",
                judge_reason or "Agent is blocked and needs user input",
                goal,
            )

        if judge_reason is None:
            verification_passed, infra_guidance = await _run_acceptance_verification_with_guidance(goal_provider, goal)
            if verification_passed:
                violations = _check_protected_integrity(goal.goal_id)
                if violations:
                    logger.warning(
                        "Goal %s completion blocked: %d protected file violation(s)",
                        goal.goal_id,
                        len(violations),
                    )
                    return _make_tamper_decision(goal, violations)

                logger.info(
                    "Goal %s completed by semantic judge (verification passed)",
                    goal.goal_id,
                )
                await finalize_goal_complete(goal_provider, goal, source="semantic_judge")
                return _make_decision("done", "Semantic judge determined goal is complete", goal)
            # Verification failed — check if retries exhausted (goal already PAUSED inside helper)
            refreshed = await goal_provider.get_goal(goal.goal_id)
            if refreshed and refreshed.status == GoalStatus.PAUSED:
                return _make_decision(
                    "suppressed",
                    f"Acceptance criteria verification failed {refreshed.verification_retries} times — paused",
                    refreshed,
                )
            if infra_guidance:
                last_judge_reason = f"Verification failed due to infrastructure environment failure:\n{infra_guidance}"

        # Track consecutive judge parse failures (circuit breaker)
        if parse_failed:
            goal = await goal_provider.record_judge_parse_result(goal.goal_id, parse_failed=True)
            if goal.consecutive_judge_parse_failures >= _MAX_CONSECUTIVE_JUDGE_PARSE_FAILURES:
                logger.warning(
                    "Goal %s auto-paused: judge returned unparseable output %d turns in a row",
                    goal.goal_id,
                    goal.consecutive_judge_parse_failures,
                )
                await goal_provider.update_status(goal.goal_id, GoalStatus.PAUSED)
                return _make_decision(
                    "suppressed",
                    f"Judge model returned unparseable output {goal.consecutive_judge_parse_failures} "
                    "turns in a row — paused to prevent token waste",
                    goal,
                )
            # Don't inject garbage reason into continuation prompt
            last_judge_reason = None
        else:
            if goal.consecutive_judge_parse_failures > 0:
                goal = await goal_provider.record_judge_parse_result(goal.goal_id, parse_failed=False)
            last_judge_reason = judge_reason

    # Refresh Goal-scoped protected_paths ContextVar so InvariantValidator
    # blocks writes to protected files during this turn.
    from myrm_agent_harness.agent.middlewares._session_context import (
        set_protected_paths,
    )

    set_protected_paths(tuple(goal.protected_paths))

    # All guards passed — inject continuation prompt
    prompt_text = build_continuation_prompt(goal, last_judge_reason=last_judge_reason)
    msg = HumanMessage(content=prompt_text, name="developer")
    collected_messages.append(msg)

    logger.info(
        "Goal %s continuing: turn=%d, tokens=%d",
        goal.goal_id,
        goal.turns_used,
        goal.tokens_used,
    )

    # Reset suppression for the new turn
    await goal_provider.reset_suppression(session_id)

    return _make_decision("continue", "All guards passed", goal, message=prompt_text)
