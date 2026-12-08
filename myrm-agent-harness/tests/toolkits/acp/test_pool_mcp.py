"""RuntimePool MCP passthrough tests."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.toolkits.acp.mcp_servers import McpServerConfig, StdioMcpServer
from myrm_agent_harness.toolkits.acp.runtime.cli.runtime import CliRuntime
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.status_updates import MCP_NOT_ATTACHED_STATUS
from myrm_agent_harness.toolkits.acp.types import (
    BackendCapabilities,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    create_event,
)
from tests.toolkits.acp.host_paths import absolute

_WORKSPACE = absolute("tmp", "ws")


def _withheld(events: list[RuntimeEvent]) -> list[object]:
    """The server names of every ``mcp_not_attached`` status update in a turn."""
    return [
        event.data["servers"]
        for event in events
        if event.type == RuntimeEventType.STATUS_UPDATE and event.data.get("status") == MCP_NOT_ATTACHED_STATUS
    ]


@pytest.mark.asyncio
async def test_run_turn_forwards_config_mcp_servers_to_backend() -> None:
    pool = RuntimePool(max_concurrent=1)
    pool.register(
        "my-agent",
        RuntimeConfig(
            backend_type="cli",
            command="my-agent",
            mcp_servers=[StdioMcpServer(name="fs", command="mcp-fs", args=["--ro"])],
        ),
    )

    backend = MagicMock()
    backend.capabilities = BackendCapabilities(supports_mcp=True)

    async def fake_run_turn(
        prompt: str,
        session_id: str,
        *,
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: object | None = None,
        history: object | None = None,
    ):
        assert mcp_servers is not None
        assert len(mcp_servers) == 1
        assert mcp_servers[0].name == "fs"
        yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

    backend.run_turn = fake_run_turn
    pool.get = MagicMock(return_value=backend)

    events = [
        event async for event in pool.run_turn("my-agent", "hello", session_id="my-agent-default", workspace=_WORKSPACE)
    ]
    assert events[-1].type == RuntimeEventType.DONE
    assert _withheld(events) == [], "a backend that takes servers has nothing to disclose"


@pytest.mark.asyncio
async def test_run_turn_explicit_mcp_overrides_config() -> None:
    pool = RuntimePool(max_concurrent=1)
    pool.register("claude", RuntimeConfig(backend_type="cli", command="claude"))

    backend = MagicMock()
    backend.capabilities = BackendCapabilities(supports_mcp=True)
    captured: list[Sequence[McpServerConfig] | None] = []

    async def fake_run_turn(
        prompt: str,
        session_id: str,
        *,
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: object | None = None,
        history: object | None = None,
    ):
        captured.append(mcp_servers)
        yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

    backend.run_turn = fake_run_turn
    pool.get = MagicMock(return_value=backend)

    override = [StdioMcpServer(name="x", command="cmd", args=[])]
    async for _ in pool.run_turn(
        "claude",
        "hi",
        session_id="claude-default",
        mcp_servers=override,
        workspace=_WORKSPACE,
    ):
        pass

    assert captured == [override]


@pytest.mark.asyncio
async def test_run_turn_serializes_same_backend_concurrent_turns() -> None:
    """Concurrent turns on the same backend must never overlap.

    Regression: a single RuntimeBackend instance (e.g. CliRuntime) holds
    mutable per-turn state (active process handle). Without a per-backend
    lock, two concurrent turns overwrite that handle and mix up process
    state (cancel target / stderr / wait).
    """
    pool = RuntimePool(max_concurrent=2)
    pool.register("claude", RuntimeConfig(backend_type="cli", command="claude"))

    backend = MagicMock()
    active = 0
    peak_active = 0

    async def fake_run_turn(
        prompt: str,
        session_id: str,
        *,
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: object | None = None,
        history: object | None = None,
    ):
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        await asyncio.sleep(0.02)
        yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")
        active -= 1

    backend.run_turn = fake_run_turn
    pool.get = MagicMock(return_value=backend)

    async def consume(session_id: str) -> None:
        async for _ in pool.run_turn("claude", "hello", session_id=session_id, workspace=_WORKSPACE):
            pass

    await asyncio.gather(consume("s1"), consume("s2"))
    assert peak_active == 1, "same-backend turns must run strictly sequentially"


@pytest.mark.asyncio
async def test_run_turn_allows_parallel_different_backends() -> None:
    """Concurrent turns on different backends must run in parallel.

    The per-backend lock must serialize turns only within one backend instance;
    unrelated backends share the global semaphore but never block each other.
    """
    pool = RuntimePool(max_concurrent=2)
    pool.register("claude", RuntimeConfig(backend_type="cli", command="claude"))
    pool.register("my-agent", RuntimeConfig(backend_type="cli", command="my-agent"))

    backend_a = MagicMock()
    backend_b = MagicMock()
    active = 0
    peak_active = 0

    def _make_fake_run_turn() -> object:
        async def fake_run_turn(
            prompt: str,
            session_id: str,
            *,
            mcp_servers: Sequence[McpServerConfig] | None = None,
            images: list[str] | None = None,
            roots: Sequence[str] | None = None,
            permissions: object | None = None,
            history: object | None = None,
        ):
            nonlocal active, peak_active
            active += 1
            peak_active = max(peak_active, active)
            await asyncio.sleep(0.02)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")
            active -= 1

        return fake_run_turn

    backend_a.run_turn = _make_fake_run_turn()  # type: ignore[method-assign]
    backend_b.run_turn = _make_fake_run_turn()  # type: ignore[method-assign]
    pool.get = MagicMock(  # type: ignore[method-assign]
        side_effect=lambda name, workspace: {"claude": backend_a, "my-agent": backend_b}[name]
    )

    async def consume(name: str) -> None:
        async for _ in pool.run_turn(name, "hello", session_id=f"s-{name}", workspace=_WORKSPACE):
            pass

    await asyncio.gather(consume("claude"), consume("my-agent"))
    assert peak_active == 2, "different-backend turns must run in parallel"


@pytest.mark.asyncio
async def test_run_turn_skips_mcp_for_unsupported_backend() -> None:
    """MCP servers must not reach a backend whose capabilities declare no MCP support."""
    pool = RuntimePool(max_concurrent=1)
    pool.register("my-agent", RuntimeConfig(backend_type="cli", command="my-agent"))
    config = pool.get_config("my-agent")
    assert config is not None

    rt = CliRuntime("my-agent", config, workspace=_WORKSPACE)
    captured: list[Sequence[McpServerConfig] | None] = []

    async def fake_run_turn(
        prompt: str,
        session_id: str,
        *,
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: object | None = None,
        history: object | None = None,
    ):
        captured.append(mcp_servers)
        yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

    rt.run_turn = fake_run_turn  # type: ignore[method-assign]
    pool.get = MagicMock(return_value=rt)

    override = [StdioMcpServer(name="fs", command="mcp-fs", args=["--ro"])]
    events = [
        event
        async for event in pool.run_turn(
            "my-agent",
            "hello",
            session_id="my-agent-default",
            mcp_servers=override,
            workspace=_WORKSPACE,
        )
    ]

    assert captured == [None], "unsupported backend must receive no mcp_servers"
    assert _withheld(events) == [["fs"]], "the turn must say which servers the backend did not take"


@pytest.mark.asyncio
async def test_run_turn_skips_config_mcp_for_unsupported_backend() -> None:
    """Config-level mcp_servers are also dropped for unsupported backends."""
    pool = RuntimePool(max_concurrent=1)
    pool.register(
        "my-agent",
        RuntimeConfig(
            backend_type="cli",
            command="my-agent",
            mcp_servers=[StdioMcpServer(name="fs", command="mcp-fs", args=["--ro"])],
        ),
    )
    config = pool.get_config("my-agent")
    assert config is not None

    rt = CliRuntime("my-agent", config, workspace=_WORKSPACE)
    captured: list[Sequence[McpServerConfig] | None] = []

    async def fake_run_turn(
        prompt: str,
        session_id: str,
        *,
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: object | None = None,
        history: object | None = None,
    ):
        captured.append(mcp_servers)
        yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

    rt.run_turn = fake_run_turn  # type: ignore[method-assign]
    pool.get = MagicMock(return_value=rt)

    events = [
        event async for event in pool.run_turn("my-agent", "hello", session_id="my-agent-default", workspace=_WORKSPACE)
    ]

    assert captured == [None], "unsupported backend must not receive config mcp_servers"
    assert _withheld(events) == [["fs"]], "the turn must say which servers the backend did not take"
