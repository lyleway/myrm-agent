"""A failed tool call as the events a person watching the run sees.

[INPUT]
- agent.errors.fault_side::FaultSide, classify_tool_fault_side (POS: Deterministic fault-side attribution.  Pure functions — no I/O, no side effects.)
- agent.middlewares.replan_middleware::ENGINE_LIMIT_KWARG (POS: Dynamic replan loop; the result that stops a tool for good names the limit it reports under this key)
- agent.streaming.step_builder::get_step_key (POS: Agent step data builder. Constructs frontend display data from tool names and arguments with per-tool-type customization.)
- agent.streaming.types::AgentEventType (POS: Streaming module core type definitions.)
- core.security.model_directed_notes::user_facing_text (POS: where a failed tool result stops being written for a person and starts being written for the model)
- toolkits.code_execution.executors.models::scrub_sensitive_info (POS: host paths and credential tokens masked out of text a person reads)
- utils.errors::ToolErrorCategory (POS: the category a step shows and the fault side is attributed from)

[OUTPUT]
- tool_error_events(): the error step event of a failed ToolMessage, then an engine-limit event when the failure is a run limit

[POS]
Error half of the ToolMessage → business event conversion. The error step and the engine-limit event show the same
scrubbed text, the part of the result written for a person, and the limit comes from the field the replan loop writes
on its result (for LangChain's tool-call limit, which has none, from the sentence the result opens with), so a tool's
own error text that quotes either sentence reports no limit. A call the tool-call limit refused carries no category of
its own, so its step gets ``tool_call_limit`` and no fault side: the run's budget was spent, no tool broke.
"""

from __future__ import annotations

import enum
from collections.abc import Iterator

from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.errors.fault_side import FaultSide, classify_tool_fault_side
from myrm_agent_harness.agent.middlewares.replan_middleware import ENGINE_LIMIT_KWARG
from myrm_agent_harness.agent.streaming.step_builder import get_step_key
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.core.security.model_directed_notes import user_facing_text
from myrm_agent_harness.toolkits.code_execution.executors.models import scrub_sensitive_info
from myrm_agent_harness.utils.errors import ToolErrorCategory
from myrm_agent_harness.utils.logger_utils import get_agent_logger

logger = get_agent_logger(__name__)

_USER_ERROR_MAX_CHARS = 500
# Cutting the notes and scrubbing cost time linear in their input and only the first _USER_ERROR_MAX_CHARS reach the
# person, so both read a bounded head that leaves room for a token that begins inside the shown part and ends after it.
_SCRUB_WINDOW_CHARS = 2000
# LangChain's tool-call limit result has no field that names the limit, only the sentence it opens with.
_TOOL_CALL_LIMIT_OPEN = "Tool call limit exceeded"
_TOOL_CALL_LIMIT_TYPE = "max_tool_calls"


def tool_error_events(msg: ToolMessage, tool_name: str, message_id: str) -> Iterator[dict[str, object]]:
    """The error step event of *msg*, then an engine-limit event when it reports a run limit."""
    content = str(msg.content) if msg.content else ""
    logger.warning(" Tool execution failed [%s]: %s", tool_name, content[:300] or "Unknown error")
    shown = _user_visible_error(content)

    event: dict[str, object] = {
        "type": AgentEventType.TASKS_STEPS.value,
        "step_key": f"{get_step_key(tool_name)}_error",
        # Carry the tool_call_id like the success path does so trace_builder
        # can pair this error step with the tool_failure record instead of
        # creating a duplicate entry.
        "tool_call_id": msg.tool_call_id or None,
        "tool_name": tool_name,
        "status": "error",
        "error": shown,
        "messageId": message_id,
    }

    # Deterministic fault-side attribution: tool errors carry an
    # error_category (ToolErrorCategory). Guard/guardrail categories (PII,
    # estop, budget guards) are triggered by user content or config →
    # OWNER; execution categories are the built-in tool itself →
    # HARNESS_TOOL. Fall back to HARNESS_TOOL when no category is attached, except for the call LangChain's cap
    # refused: the run's own budget was spent before the call ran, so no tool is at fault.
    limit_type = _engine_limit_type(msg, content)
    if error_category := msg.additional_kwargs.get("error_category"):
        category_value = _error_category_value(error_category)
        event["error_category"] = category_value
        event["fault_side"] = classify_tool_fault_side(category_value).value
    elif limit_type == _TOOL_CALL_LIMIT_TYPE:
        event["error_category"] = ToolErrorCategory.TOOL_CALL_LIMIT.value
        event["fault_side"] = classify_tool_fault_side(ToolErrorCategory.TOOL_CALL_LIMIT.value).value
    else:
        event["fault_side"] = FaultSide.HARNESS_TOOL.value

    if error_hint := msg.additional_kwargs.get("error_hint"):
        event["error_hint"] = scrub_sensitive_info(str(error_hint))

    yield event

    if limit_type:
        yield {
            "type": AgentEventType.ENGINE_LIMIT_REACHED.value,
            "data": {
                "limit_type": limit_type,
                "tool_name": tool_name,
                "message": shown,
                # Engine budget limit — the agent pipeline stopped the run,
                # not the model or a tool: attribute to HARNESS_PIPELINE.
                "fault_side": FaultSide.HARNESS_PIPELINE.value,
            },
            "messageId": message_id,
        }


def _user_visible_error(content: str) -> str:
    """The part of *content* written for a person, scrubbed first and cut after.

    Cutting first would leave a credential that straddles the cut too short to be recognised, and its first
    characters would stay readable.
    """
    head = user_facing_text(content, _SCRUB_WINDOW_CHARS)
    return scrub_sensitive_info(head)[:_USER_ERROR_MAX_CHARS] or "Unknown error"


def _engine_limit_type(msg: ToolMessage, content: str) -> str | None:
    """The run limit *msg* reports, or ``None``.

    A tool's own error text can quote either limit sentence anywhere, so only the field the replan loop writes and
    the sentence LangChain's result opens with count.
    """
    limit = msg.additional_kwargs.get(ENGINE_LIMIT_KWARG)
    if isinstance(limit, str) and limit:
        return limit
    return _TOOL_CALL_LIMIT_TYPE if content.startswith(_TOOL_CALL_LIMIT_OPEN) else None


def _error_category_value(raw: object) -> str:
    """Normalize a ``ToolErrorCategory`` to its wire value.

    ``ToolErrorCategory`` is a plain ``str`` mixin enum and does not override ``__str__``, so
    ``str(ToolErrorCategory.ESTOP)`` renders as ``'ToolErrorCategory.ESTOP'`` rather than ``'estop'``. The
    frontend cannot branch on a Python class path, and ``classify_tool_fault_side`` holds value-form strings
    (``"estop"``, ``"guardrail_blocked"``), so it would abstain to ``FaultSide.UNKNOWN`` for owner-caused guard
    blocks. Reading ``.value`` keeps the wire format identical to the ``*.value`` sites elsewhere
    (``web_fetch_agent_tools.py``).
    """
    if isinstance(raw, enum.Enum):
        return str(raw.value)
    return str(raw)
