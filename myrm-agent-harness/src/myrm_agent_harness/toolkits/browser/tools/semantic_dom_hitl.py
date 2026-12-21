"""Shared semantic DOM HITL gate for all browser interaction paths.

[INPUT]
- toolkits.browser.tools._semantic_risk::classify_interaction_risk (POS: ARIA ref risk)
- toolkits.browser.tools._semantic_risk::classify_js_eval_risk (POS: JS eval risk)
- langgraph.types::interrupt (POS: LangGraph HITL interrupt mechanism)
- core.security.audit::record_decision (POS: Security decision audit trail)
- core.context_vars::stash_approval_note (POS: The human's note on an approval, handed to the model)
- core.security.hitl_decision::approval_guidance, is_approved, rejection_feedback (POS: 人工审批答复唯一解读)
- exceptions::BrowserError (POS: root of the browser toolkit exception hierarchy)
- utils.runtime.user_control::in_plan (POS: whether the call is a step of a plan made in advance, such as a script)

[OUTPUT]
- ActivePageSource: the one thing the guards need from a session, its active page (any session mixin host provides it)
- ScriptApprovalRequiredError: a script's step needs a person's approval, which a script cannot ask for
- BatchApprovalRequiredError: a step that follows others in a batch needs a person's approval, which it cannot ask for
- following_earlier_steps: marks the gate calls made inside as steps that follow others of the same tool call
- enforce_semantic_interaction_guard: Gate click/dblclick on high-risk ARIA refs; the caller's `ensure_target` check runs first, so a gone element is refused before anyone is asked
- enforce_js_eval_guard: Gate mutating browser_manage evaluate expressions

[POS]
Single HITL approval path for browser_interact_tool, browser_execute_script
(session.interact / session.evaluate), and browser_manage evaluate — prevents guard bypass. Resuming an approval
runs the interrupted tool call again from its first line, so the path may ask only where nothing has run yet in that
call. Inside a script it cannot ask: an interrupt would unwind the script, and resuming would run its earlier steps
again. A high-risk step there is refused with `ScriptApprovalRequiredError`, which stops the script. A step that
follows others of a batch is refused the same way with `BatchApprovalRequiredError`, which the batch turns into a
notice; only the first step of a batch may ask.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Protocol

from myrm_agent_harness.toolkits.browser.exceptions import BrowserError
from myrm_agent_harness.toolkits.browser.tools._semantic_risk import (
    SemanticRiskLevel,
    classify_interaction_risk,
    classify_js_eval_risk,
)
from myrm_agent_harness.utils.runtime.user_control import in_plan

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from patchright.async_api import Page

    from myrm_agent_harness.toolkits.browser.snapshot.aria_types import RefInfo

logger = logging.getLogger(__name__)

_after_earlier_steps: ContextVar[bool] = ContextVar("browser_hitl_after_earlier_steps", default=False)


class ActivePageSource(Protocol):
    """What an approval card needs from a session: the page whose URL it names."""

    def get_active_page(self) -> Page: ...


class ScriptApprovalRequiredError(BrowserError):
    """A step of a running script needs a person's approval, and a script has no way to ask for it.

    The script was written before this step was reached and cannot pause for a person, so it stops here;
    the model redoes the step where a person can be asked.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(
            f"Script stopped: a step needs a person's approval ({reason}) and a script cannot ask for it. "
            "The steps before this one already ran. Do this step outside a script (browser_interact_tool, "
            "or browser_manage_tool for JavaScript), which asks the person, then take a fresh snapshot "
            "and plan the rest from what the page shows.",
            error_code="SCRIPT_STEP_NEEDS_APPROVAL",
        )


class BatchApprovalRequiredError(BrowserError):
    """A step that follows others in a batch needs a person's approval, and it cannot ask for it.

    Asking would interrupt the tool call, and resuming it runs the call again from its first step: the steps before
    this one would run twice. So the step is not run; the batch ends here and the model asks for it in a call of its own.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(
            f"[APPROVAL_NEEDED] This step needs a person's approval ({reason}) and was not run: a step that "
            "follows others in a batch cannot ask for it. The steps before it already ran. Do this step in its own "
            "browser_interact_tool call (without steps), which asks the person, then take a fresh snapshot "
            "and plan the rest from what the page shows.",
            error_code="BATCH_STEP_NEEDS_APPROVAL",
        )


@contextmanager
def following_earlier_steps() -> Iterator[None]:
    """Mark the gate calls made inside as a step that follows others of the same tool call."""
    token = _after_earlier_steps.set(True)
    try:
        yield
    finally:
        _after_earlier_steps.reset(token)


async def _require_hitl_approval(
    *,
    session: ActivePageSource,
    tool_name: str,
    reason: str,
    tool_input: dict[str, object],
    element: dict[str, str] | None = None,
) -> str | None:
    """Return a block message when the user rejects; None when approved; raise where nobody can be asked.

    Nobody can be asked inside a script, nor in a batch after its first step: resuming runs the call again.
    """
    from langgraph.types import interrupt

    from myrm_agent_harness.core.context_vars import stash_approval_note
    from myrm_agent_harness.core.security.audit import record_decision
    from myrm_agent_harness.core.security.hitl_decision import (
        approval_guidance,
        is_approved,
        rejection_feedback,
    )

    page_url = ""
    try:
        page_url = session.get_active_page().url
    except Exception:
        logger.debug("Failed to retrieve page URL for semantic DOM guard")

    logger.warning(
        "[SEMANTIC_DOM_GUARD] High-risk action blocked for approval: tool=%s url=%s reason=%s",
        tool_name,
        page_url,
        reason,
    )

    if in_plan():
        record_decision(tool_name, "DENY", f"Semantic DOM guard: a script cannot ask for approval: {reason}")
        raise ScriptApprovalRequiredError(reason)
    if _after_earlier_steps.get():
        record_decision(tool_name, "DENY", f"Semantic DOM guard: a batch step after the first cannot ask: {reason}")
        raise BatchApprovalRequiredError(reason)

    record_decision(tool_name, "ASK", f"Semantic DOM guard: {reason}")

    hitl_payload: dict[str, object] = {
        "action_type": "high_risk_dom_action",
        "tool_name": tool_name,
        "tool_input": tool_input,
        "reason": reason,
        "page_url": page_url,
    }
    if element is not None:
        hitl_payload["element"] = element

    try:
        user_response = interrupt(hitl_payload)
    except RuntimeError:
        # Fail-closed: without a LangGraph execution context no human can ever
        # confirm this action, so a high-risk target must be blocked instead of
        # silently auto-approved (unattended paths must not bypass the gate).
        record_decision(tool_name, "NO_CONTEXT_DENIED", "No LangGraph context — fail-closed deny")
        return (
            "[BLOCKED] High-risk action requires human approval, but no interactive agent "
            f"session is available to confirm it: {reason}. Re-run this step inside an agent "
            "chat so a human can approve it, or find an alternative approach."
        )

    if not is_approved(user_response):
        record_decision(
            tool_name,
            "USER_REJECTED",
            f"User rejected high-risk DOM action: {reason}",
        )
        feedback = rejection_feedback(user_response)
        return (
            f"[BLOCKED] User rejected this action: {reason}."
            + (f" Feedback: {feedback}" if feedback else "")
            + " Please find an alternative approach."
        )

    record_decision(
        tool_name,
        "USER_APPROVED",
        f"User approved high-risk DOM action: {reason}",
    )
    stash_approval_note(approval_guidance(user_response))
    return None


async def enforce_semantic_interaction_guard(
    *,
    session: ActivePageSource,
    tool_name: str,
    action: str,
    ref: str,
    ref_info: RefInfo | None,
    text: str = "",
    ensure_target: Callable[[], Awaitable[None]] | None = None,
) -> str | None:
    """Gate click/dblclick and key activation mutations on high-risk ARIA refs. Returns block message or None.

    `ensure_target` runs only when a person would be asked, and raises when the element is gone: nobody is asked
    to approve an action that cannot run.
    """
    if ref_info is None or not isinstance(getattr(ref_info, "name", None), str):
        return None

    verdict = classify_interaction_risk(action, ref_info, text)
    if verdict.level is not SemanticRiskLevel.HIGH:
        return None

    if ensure_target is not None:
        await ensure_target()
    return await _require_hitl_approval(
        session=session,
        tool_name=tool_name,
        reason=verdict.reason,
        tool_input={"action": action, "ref": ref, "text": text},
        element={
            "role": ref_info.role,
            "name": ref_info.name,
            "ref": ref,
            **({"key": text} if action == "press" else {}),
        },
    )


async def enforce_js_eval_guard(
    *,
    session: ActivePageSource,
    tool_name: str,
    expression: str,
) -> str | None:
    """Gate mutating JS evaluate expressions. Returns block message or None."""
    verdict = classify_js_eval_risk(expression)
    if verdict.level is not SemanticRiskLevel.HIGH:
        return None

    return await _require_hitl_approval(
        session=session,
        tool_name=tool_name,
        reason=verdict.reason,
        tool_input={"action": "evaluate", "expression": expression},
    )
