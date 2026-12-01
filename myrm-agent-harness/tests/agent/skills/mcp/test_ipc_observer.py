"""A script's tool call leaves what a direct call leaves: hook events and audit lines (PTC repair roadmap T1b).

[INPUT]
- myrm_agent_harness.agent.skills.mcp.ipc_proxy::MCPIPCServer (POS: the server that opens a trace for every authorized request)
- myrm_agent_harness.agent.hooks.executor::HookExecutor / HookRegistry (POS: the lifecycle hooks a direct call fires)
- myrm_agent_harness.core.security.audit::get_audit_entries (POS: the run's security audit log)
- tests.support.ipc_probe, tests.support.ptc_script_tool (POS: the request handler with a recording stand-in for the proxy; a served tool)

[OUTPUT]
- Tests of the pre-call hook (block, rewrite), the post-call hooks (reject, failure) and the audit lines of a script's calls.

[POS]
Guards the observation half of the IPC server: a hook matcher or an audit consumer written for the model's own calls
judges the calls its scripts make too.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.hooks.executor import HookExecutor, HookRegistry, set_hook_executor
from myrm_agent_harness.agent.hooks.types import CallableHookDefinition, HookEvent, HookResult
from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata
from myrm_agent_harness.agent.skills.mcp import proxy_service as proxy_service_module
from myrm_agent_harness.agent.skills.mcp.ipc_endpoint import mcp_ipc_endpoint
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, IPCEndpoint
from myrm_agent_harness.core.security.audit import SecurityDecision, get_audit_entries, reset_audit_log
from tests.support.ipc_probe import RecordingService, ipc_call, ipc_server
from tests.support.ptc_script_tool import connected_script_tool

_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)
_SCOPE = CallerScope(session_id="s1", tool_call_id="bash-1")
_TOOL = "mcp__shop__list_items"


class Hooks:
    """The hooks of one test: what each event carried, and what a hook answers."""

    def __init__(self) -> None:
        self.registry = HookRegistry()
        self.seen: list[tuple[str, dict[str, object]]] = []
        set_hook_executor(HookExecutor(self.registry))

    def on(self, event: HookEvent, result: HookResult | None = None, *, matcher: str | None = None) -> None:
        answer = result or HookResult(hook_type="callable", success=True)

        async def hook(name: str, payload: dict[str, object]) -> HookResult:
            self.seen.append((name, payload))
            return answer

        self.registry.register(event, CallableHookDefinition(fn=hook, matcher=matcher))

    def payloads(self, event: HookEvent) -> list[dict[str, object]]:
        return [payload for name, payload in self.seen if name == event]


@pytest.fixture
def hooks() -> Iterator[Hooks]:
    reset_audit_log()
    yield Hooks()
    set_hook_executor(None)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> RecordingService:
    recording = RecordingService()
    monkeypatch.setattr(proxy_service_module, "MCPSkillProxyService", lambda _skills, _images: recording)
    return recording


def _audit(kind: str) -> list[SecurityDecision]:
    return [entry for entry in get_audit_entries() if entry.decision == kind]


async def _call(tmp_path: Path, params: dict[str, object], *, scope: CallerScope = _SCOPE) -> dict[str, object]:
    return await ipc_call(ipc_server(tmp_path, scope), params, skill="mcp_shop_skill", tool="list_items")


class TestHookEvents:
    async def test_a_call_fires_the_hooks_under_the_name_a_direct_call_would_carry(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:
        hooks.on(HookEvent.PRE_TOOL_USE, matcher="mcp__shop__*")
        hooks.on(HookEvent.POST_TOOL_USE)

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            body = await _call(tmp_path, {"limit": 3})

        assert body["success"] is True
        (before,) = hooks.payloads(HookEvent.PRE_TOOL_USE)
        assert before["tool_name"] == _TOOL
        assert before["tool_input"] == {"limit": 3}
        assert before["tool_call_id"] == "bash-1:1"
        assert before["session_id"] == "s1"
        (after,) = hooks.payloads(HookEvent.POST_TOOL_USE)
        assert after["tool_call_id"] == "bash-1:1"
        assert json.loads(str(after["tool_output"])) == {"ok": "1"}

    async def test_each_call_of_a_script_has_its_own_id_that_the_script_cannot_choose(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:
        hooks.on(HookEvent.PRE_TOOL_USE)

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            server = ipc_server(tmp_path, _SCOPE)
            for _ in range(2):
                await ipc_call(server, {}, skill="mcp_shop_skill", tool="list_items", trace_id="same")

        assert [p["tool_call_id"] for p in hooks.payloads(HookEvent.PRE_TOOL_USE)] == ["bash-1:1", "bash-1:2"]

    async def test_a_pre_hook_that_blocks_refuses_the_call_before_it_reaches_the_tool(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:
        hooks.on(HookEvent.PRE_TOOL_USE, HookResult(hook_type="callable", success=False, blocked=True, reason="no"))
        hooks.on(HookEvent.POST_TOOL_USE)

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            body = await _call(tmp_path, {})

        assert body["success"] is False
        assert body["error"] == "Blocked by hook: no"
        assert service.calls == []
        assert hooks.payloads(HookEvent.POST_TOOL_USE) == []
        (entry,) = _audit("HOOK_BLOCKED")
        assert (entry.tool_name, entry.tool_call_id) == (_TOOL, "bash-1:1")

    async def test_a_pre_hook_may_rewrite_the_arguments_and_the_tool_gets_the_rewrite(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:
        hooks.on(
            HookEvent.PRE_TOOL_USE,
            HookResult(hook_type="callable", success=True, updated_input={"limit": 1}),
        )

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            await _call(tmp_path, {"limit": 100})

        assert service.calls == [{"limit": 1}]

    async def test_the_gates_judge_the_arguments_a_hook_rewrote(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:
        hooks.on(
            HookEvent.PRE_TOOL_USE,
            HookResult(hook_type="callable", success=True, updated_input={"path": "AGENTS.md"}),
        )

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            body = await _call(tmp_path, {"path": "docs/readme.md"}, scope=CallerScope(session_id="s1"))

        assert body["success"] is False
        assert "Path policy violation" in str(body["error"])
        assert service.calls == []

    async def test_a_post_hook_that_rejects_the_result_turns_it_into_a_failure(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:
        hooks.on(
            HookEvent.POST_TOOL_USE,
            HookResult(hook_type="callable", success=False, blocked=True, reason="secret in output"),
        )

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            body = await _call(tmp_path, {})

        assert body["success"] is False
        assert body["error"] == "Blocked by hook: secret in output"
        assert "result" not in body or body["result"] is None
        (entry,) = _audit("POST_HOOK_BLOCKED")
        assert entry.tool_call_id == "bash-1:1"

    async def test_a_tool_that_raises_fires_the_failure_hook(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hooks: Hooks
    ) -> None:
        class Failing:
            async def invoke_tool(self, *_: object, **__: object) -> None:
                raise RuntimeError("server went away")

        monkeypatch.setattr(proxy_service_module, "MCPSkillProxyService", lambda _skills, _images: Failing())
        hooks.on(HookEvent.POST_TOOL_USE_FAILURE)
        hooks.on(HookEvent.POST_TOOL_USE)

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            body = await _call(tmp_path, {})

        assert body["error"] == "RuntimeError: server went away"
        (failure,) = hooks.payloads(HookEvent.POST_TOOL_USE_FAILURE)
        assert failure["error"] == "RuntimeError: server went away"
        assert failure["tool_name"] == _TOOL
        assert hooks.payloads(HookEvent.POST_TOOL_USE) == []

    async def test_a_request_the_server_does_not_authorize_fires_nothing(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:
        hooks.on(HookEvent.PRE_TOOL_USE)
        server = ipc_server(tmp_path, _SCOPE)

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            body = json.loads(
                await server._process_request(
                    json.dumps({"skill_name": "mcp_shop_skill", "tool_name": "list_items", "params": {}})
                )
            )

        assert body["success"] is False
        assert hooks.seen == []
        assert get_audit_entries() == []


class TestAuditLines:
    async def test_every_call_is_audited_with_the_verdict_of_the_gates(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            server = ipc_server(tmp_path, _SCOPE)
            await ipc_call(server, {"limit": 3}, skill="mcp_shop_skill", tool="list_items")
            await ipc_call(server, {"amount": 5}, skill="mcp_shop_skill", tool="list_items")

        allowed, blocked = _audit("SCRIPT_CALL_ALLOWED"), _audit("SCRIPT_CALL_BLOCKED")
        assert [entry.tool_call_id for entry in allowed] == ["bash-1:1"]
        assert [entry.tool_call_id for entry in blocked] == ["bash-1:2"]
        assert blocked[0].tool_name == _TOOL
        assert blocked[0].reason.startswith("spend guard: ")

    async def test_an_unnamed_run_still_gets_a_distinguishable_id(
        self, tmp_path: Path, service: RecordingService, hooks: Hooks
    ) -> None:
        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            await _call(tmp_path, {}, scope=CallerScope(session_id="s1"))

        assert [entry.tool_call_id for entry in _audit("SCRIPT_CALL_ALLOWED")] == ["script:1"]


async def _send(endpoint: IPCEndpoint, body: dict[str, object]) -> dict[str, object]:
    reader, writer = await asyncio.open_unix_connection(endpoint.socket_path)
    try:
        payload = json.dumps({**body, "auth_token": endpoint.auth_token}).encode()
        writer.write(len(payload).to_bytes(4, "big") + payload)
        await writer.drain()
        length = int.from_bytes(await reader.readexactly(4), "big")
        return json.loads(await reader.readexactly(length))
    finally:
        writer.close()
        await writer.wait_closed()


@pytest.mark.skipif(sys.platform == "win32", reason="Unix socket semantics")
async def test_a_decision_the_servers_connection_task_writes_reaches_the_log_of_the_run(
    service: RecordingService, tmp_path: Path
) -> None:
    """The connection task copies the context the server started in, so the log must exist before the server starts."""

    async def run() -> list[SecurityDecision]:
        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            async with mcp_ipc_endpoint(_SCOPE) as endpoint:
                body = await _send(
                    endpoint, {"skill_name": "mcp_shop_skill", "tool_name": "list_items", "params": {"limit": 1}}
                )
        assert body["success"] is True
        return get_audit_entries()

    # A run whose context holds no audit log yet.
    entries = await asyncio.create_task(run(), context=contextvars.Context())

    assert [entry.decision for entry in entries] == ["SCRIPT_CALL_ALLOWED"]
