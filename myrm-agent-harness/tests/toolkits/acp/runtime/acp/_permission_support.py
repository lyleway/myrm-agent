"""Shared helpers for the permission policy tests: the broker a test asks and the calls it builds."""

from __future__ import annotations

from pathlib import Path

from acp.schema import (
    PermissionOption,
    ToolCallUpdate,
)

from myrm_agent_harness.toolkits.acp.runtime.acp.permission_policy import AcpPermissionPolicy
from myrm_agent_harness.toolkits.acp.types import (
    PermissionBroker,
    PermissionMode,
    PermissionRequest,
    PermissionVerdict,
)

_ALL_OPTIONS = [
    PermissionOption(option_id="always-allow", name="Always", kind="allow_always"),
    PermissionOption(option_id="allow", name="Allow", kind="allow_once"),
    PermissionOption(option_id="always-reject", name="Never", kind="reject_always"),
    PermissionOption(option_id="reject", name="Reject", kind="reject_once"),
]


class _Broker:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.asked: list[PermissionRequest] = []

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self.asked.append(request)
        return PermissionVerdict(allowed=self.allowed)


def _policy(
    workspace: Path, mode: PermissionMode = "safe", broker: PermissionBroker | None = None
) -> AcpPermissionPolicy:
    policy = AcpPermissionPolicy(mode, "gemini", str(workspace))
    policy.begin_turn(broker, "chat-1")
    return policy


def _call(kind: str | None = "edit", **fields: object) -> ToolCallUpdate:
    return ToolCallUpdate.model_validate({"tool_call_id": "call-1", "kind": kind, "title": "Do it", **fields})
