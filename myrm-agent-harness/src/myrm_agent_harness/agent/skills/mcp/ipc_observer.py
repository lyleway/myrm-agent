"""What a script's tool call leaves behind: hook events and audit lines.

A tool the model calls directly passes the hook stages and the audit log of the tool-call middleware. A script's calls
reach their tools through the IPC server instead, so the server gives each one the same: the pre-call hook that may
block or rewrite it, the audit line, and the post-call hooks that may turn its result into a failure.

[INPUT]
- ipc_types::CallerScope, MCPIPCRequest (POS: the run a server serves and the request under inspection)
- script_tool::resolve_script_tool (POS: the prefixed tool name a request reaches, as the proxy resolves it)
- agent.hooks.executor::fire_hook / agent.hooks.types::HookEvent (POS: the lifecycle hooks the tool-call middleware fires)
- agent.security.audit::record_decision (POS: security audit log)

[OUTPUT]
- ScriptCallTrace: one script call as the hooks and the audit log see it.

[POS]
Observation half of the PTC IPC backbone; ``MCPIPCServer._process_request`` opens a trace for every authorized request.
The hook events carry the tool name the model's own call to that tool would carry, so a hook matcher written for
``mcp__github__*`` judges the script's calls too, and the tool-call broadcaster publishes them to the stream and the
event log as it does the model's.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.skills.mcp.script_tool import resolve_script_tool

if TYPE_CHECKING:
    from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, MCPIPCRequest


class ScriptCallTrace:
    """One script call, from the pre-call hook to its outcome."""

    def __init__(self, request: MCPIPCRequest, scope: CallerScope, sequence: int) -> None:
        self._request = request
        self._scope = scope
        # The server counts the calls; the script's own ``trace_id`` is only a log label and may repeat.
        self.call_id = f"{scope.tool_call_id or 'script'}:{sequence}"
        self.tool_name = resolve_script_tool(request.skill_name, request.tool_name) or (
            f"{request.skill_name}.{request.tool_name}"
        )

    def _payload(self, **fields: object) -> dict[str, object]:
        return {
            "tool_name": self.tool_name,
            "tool_input": self._request.params,
            "tool_call_id": self.call_id,
            "session_id": self._scope.session_id or "",
            **fields,
        }

    async def before(self) -> str | None:
        """Fire the pre-call hook; the refusal text when a hook blocks the call. A hook may rewrite the arguments."""
        from myrm_agent_harness.agent.hooks.executor import fire_hook
        from myrm_agent_harness.agent.hooks.types import HookEvent
        from myrm_agent_harness.agent.security.audit import record_decision

        outcome = await fire_hook(HookEvent.PRE_TOOL_USE, self._payload())
        if outcome.blocked:
            record_decision(self.tool_name, "HOOK_BLOCKED", outcome.reason, tool_call_id=self.call_id)
            return f"Blocked by hook: {outcome.reason}"
        if outcome.updated_input is not None:
            self._request.params = dict(outcome.updated_input)
        return None

    def refused(self, gate: str, message: str) -> None:
        """Audit a call a gate of the server refused."""
        from myrm_agent_harness.agent.security.audit import record_decision

        record_decision(self.tool_name, "SCRIPT_CALL_BLOCKED", f"{gate}: {message}", tool_call_id=self.call_id)

    def allowed(self) -> None:
        """Audit a call every gate let through."""
        from myrm_agent_harness.agent.security.audit import record_decision

        record_decision(
            self.tool_name, "SCRIPT_CALL_ALLOWED", "script call passed the server's gates", tool_call_id=self.call_id
        )

    async def succeeded(self, result: object) -> str | None:
        """Fire the post-call hooks; the failure text when a hook rejects the result."""
        from myrm_agent_harness.agent.hooks.executor import fire_hook
        from myrm_agent_harness.agent.hooks.types import HookEvent
        from myrm_agent_harness.agent.security.audit import record_decision

        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        outcome = await fire_hook(HookEvent.POST_TOOL_USE, self._payload(tool_output=text))
        if outcome.blocked or not outcome.all_succeeded:
            reason = outcome.reason or "a post-call hook failed"
            record_decision(self.tool_name, "POST_HOOK_BLOCKED", reason, tool_call_id=self.call_id)
            return f"Blocked by hook: {reason}"
        return None

    async def failed(self, error: str) -> None:
        """Fire the failure hooks for a call whose tool raised."""
        from myrm_agent_harness.agent.hooks.executor import fire_hook
        from myrm_agent_harness.agent.hooks.types import HookEvent

        await fire_hook(HookEvent.POST_TOOL_USE_FAILURE, self._payload(error=error))
