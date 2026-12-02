"""Helpers for persisting LangGraph interrupt payloads as approval records.

[INPUT]
- LangGraph interrupt dict from streaming bridge (flat or nested ``payload``)
- myrm_agent_harness.agent.errors::TOOL_STUCK_ACTION_TYPE (POS: action_type of the interrupt a loop guard pause raises)

[OUTPUT]
- extract_approval_registry_payload: ApprovalRegistry payload SSOT for SSE interrupts
- event_awaits_answer: whether a stream event leaves its turn waiting on the user's answer
- is_tool_stuck_pause: whether an interrupt is a loop guard pause, which is no approval
- is_browser_takeover_request: whether an interrupt asks a person to act in the browser, which approves nothing
- is_held_for_person_request: whether a tool approval holds a call only the user may answer, as the harness marked it

[POS]
Shared approval payload normalization for streaming.py, the pooled stream pipeline, the stream collector, the voice
bridge, the channel stream mapper, the phase stepper, the kanban run's stream accumulator and approval persistence
tests. The web app and the browser extension side panel tell a loop guard pause apart on the client by the same
``action_type``. Which calls are held for the user is the harness's verdict, read off the payload's review configs
and never derived here.
"""

from __future__ import annotations

from myrm_agent_harness.agent.errors import TOOL_STUCK_ACTION_TYPE

# ``action_type`` of the interrupt the browser toolkit's ``browser_ask_human`` tool raises.
BROWSER_TAKEOVER_ACTION_TYPE = "browser_takeover"

_APPROVAL_META_KEYS = frozenset(
    {
        "approval_id",
        "severity",
        "reason",
        "action_type",
        "type",
        "messageId",
        "chat_id",
        "user_id",
        "status",
        "expires_at",
        "thread_id",
        "payload",
    }
)


def is_tool_stuck_pause(interrupt_data: object) -> bool:
    """True for the loop guard's pause: the run stopped on repeated tool failures.

    It reaches the stream as an ``approval_required`` event, but nothing waits on an answer: a new message from the
    user continues the chat. So it is no approval record and no turn left open.
    """
    return isinstance(interrupt_data, dict) and interrupt_data.get("action_type") == TOOL_STUCK_ACTION_TYPE


# The event types a turn can end on while it waits for the user's answer.
_AWAITING_ANSWER_EVENT_TYPES = ("approval_required", "tool_approval_request", "clarification_required")


def event_awaits_answer(event: object) -> bool:
    """True for a stream event that leaves its turn waiting on the user's answer: an approval or a clarification.

    The stream loop files and announces the card, and the pipeline parks the turn's unit for the resume, on this one
    verdict. A loop guard pause arrives as an ``approval_required`` event too, yet nothing waits on it.
    """
    if isinstance(event, dict):
        event_type, data = event.get("type"), event.get("data", {})
    else:
        event_type, data = getattr(event, "type", None), getattr(event, "data", {})
    return event_type in _AWAITING_ANSWER_EVENT_TYPES and not is_tool_stuck_pause(data)


def is_browser_takeover_request(interrupt_data: object) -> bool:
    """True for ``browser_ask_human``'s interrupt: the agent needs a person to act in the browser (a login, a captcha).

    It reaches the stream as an ``approval_required`` event too, yet there is nothing to approve: the person does the step.
    """
    return isinstance(interrupt_data, dict) and interrupt_data.get("action_type") == BROWSER_TAKEOVER_ACTION_TYPE


def is_held_for_person_request(interrupt_data: object) -> bool:
    """True for a tool approval that holds a call only the user may answer (a review config says ``heldForPerson``).

    No timer, no automatic approver and no unattended run may answer such a card; the harness decides which calls
    those are, so a card that holds even one makes the whole request one.
    """
    if not isinstance(interrupt_data, dict):
        return False
    review_configs = interrupt_data.get("reviewConfigs")
    return isinstance(review_configs, list) and any(
        isinstance(config, dict) and config.get("heldForPerson") is True for config in review_configs
    )


def extract_approval_registry_payload(approval_data: dict[str, object]) -> dict[str, object]:
    """Return payload dict for ApprovalRegistry from SSE interrupt data.

    Nested ``payload`` wins when present. Flat semantic DOM HITL interrupts
    (``tool_input``, ``element``, ``page_url`` at top level) are folded in.
    """
    nested_payload = approval_data.get("payload")
    if isinstance(nested_payload, dict) and nested_payload:
        return dict(nested_payload)
    return {k: v for k, v in approval_data.items() if k not in _APPROVAL_META_KEYS and v is not None}
