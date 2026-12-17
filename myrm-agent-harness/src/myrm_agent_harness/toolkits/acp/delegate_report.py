"""What a delegated turn reports: its usage and counts, the notice steps the UI words itself, the note the model gets
when an agent stopped early and the receipt it gets when the turn failed.

[INPUT]
- myrm_agent_harness.core.events.types::AgentEventType (POS: streaming event types and enums, framework-agnostic)
- myrm_agent_harness.toolkits.acp.status_updates::StopReason (POS: ACP status_update vocabulary: the notices a turn reports to its host, and the factories that build them)
- myrm_agent_harness.toolkits.acp.types::AcpErrorCode (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module)

[OUTPUT]
- DelegateUsage: Token usage statistics from an external agent delegation.
- DelegateMeta: Metadata collected during an external agent delegation turn.
- DelegatedTurnError: a delegated turn that ended in an error, with the text and tool calls it had produced by then
- failure_receipt: what the model is told when a delegation failed (the one place that words it)
- STOP_NOTES: what the model is told when an agent ended its turn before it finished
- notice_step: a title-only step the UI words itself, shown as finished unless it is given another state
- as_int: best-effort int coercion of a loosely typed event payload

[POS]
Leaf helpers of ``delegate_turn`` and ``acp_agent_tools``: the shapes a model-initiated delegation hands back,
kept apart from the loop that collects them.
"""

from __future__ import annotations

from typing import NotRequired, TypedDict

from myrm_agent_harness.core.events.types import AgentEventType
from myrm_agent_harness.toolkits.acp.status_updates import StopReason
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode


class DelegateUsage(TypedDict):
    """Token usage statistics from an external agent delegation."""

    input_tokens: int
    output_tokens: int
    total_tokens: int


class DelegateMeta(TypedDict):
    """Metadata collected during an external agent delegation turn."""

    tool_calls: int
    errors: int
    usage: NotRequired[DelegateUsage]


class DelegatedTurnError(RuntimeError):
    """A delegated turn that ended in an error, with what the agent had said and done until then.

    ``str(error)`` is the reason its runtime gave, ``code`` the category of the failure and ``retryable`` the runtime's
    own verdict on whether starting the same work again can get past it. ``text`` is the output the turn had produced
    (already cut at the agent's response limit) and ``tool_calls`` the tools it had started.
    """

    def __init__(
        self, reason: str, *, code: AcpErrorCode, retryable: bool, text: str = "", tool_calls: int = 0
    ) -> None:
        super().__init__(reason)
        self.code = code
        self.retryable = retryable
        self.text = text
        self.tool_calls = tool_calls

    @property
    def crashed_before_any_tool_call(self) -> bool:
        """Whether the agent's process died before its first tool call: the one failure its task is run again after.

        Without a tool call the agent has changed nothing, so a second run repeats no work. After one it may have
        changed the workspace, and a rate limit or a server error is a failure the agent has already retried itself.
        """
        return self.retryable and self.code is AcpErrorCode.PROCESS_CRASHED and self.tool_calls == 0


_WORKSPACE_MAY_HAVE_CHANGED = (
    "The agent may have changed the workspace before it failed; check what it did before carrying on."
)


def failure_receipt(agent_name: str, failure: DelegatedTurnError, elapsed: float) -> str:
    """What the model is told when a delegation failed: the cause and how far the agent got before it.

    A failure before the agent said or did anything is one line. Otherwise the first line carries the facts, a started
    tool adds the warning about the workspace, and the output the agent had produced follows.
    """
    head = f"[error] Delegation to '{agent_name}' failed"
    output = failure.text.strip()
    if not output and failure.tool_calls == 0:
        return f"{head}: {failure.code}: {failure}"

    tools = f"{failure.tool_calls} tool call{'' if failure.tool_calls == 1 else 's'}"
    lines = [f"{head} ({failure.code}) after {elapsed:.1f}s and {tools}: {failure}"]
    if failure.tool_calls:
        lines.append(_WORKSPACE_MAY_HAVE_CHANGED)
    if output:
        lines += ["", "Output before the failure:", output]
    return "\n".join(lines)


# What the model is told when an agent ended its turn before it finished; the model decides whether to carry on.
STOP_NOTES = {
    StopReason.MAX_TOKENS: "[stopped — the agent reached its output limit; the reply above is incomplete]",
    StopReason.MAX_TURN_REQUESTS: "[stopped — the agent reached its own turn limit]",
    StopReason.REFUSAL: "[stopped — the agent declined to continue]",
}


def notice_step(agent_name: str, kind: str, state: str = "completed") -> dict[str, object]:
    """A step the UI words itself (title only): ``kind`` picks the sentence, ``state`` how the step is shown."""
    return {
        "type": AgentEventType.TASKS_STEPS.value,
        "step_key": f"delegation_{agent_name}_{kind}",
        "tool_name": f"delegate:{agent_name}",
        "status": state,
        "data": [],
    }


def as_int(value: object) -> int:
    """Best-effort int coercion for loosely-typed (``object``) event payloads."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return 0
