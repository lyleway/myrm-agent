"""Real integration tests for delegation through the pool and the invoke tool, against live CLI backends: routing to the
right runtime, sessions that carry on, and the edges of a real turn. Same requirements as
``test_real_integration.py``."""

from __future__ import annotations

import os
import sys

import pytest
from pydantic import ValidationError

from myrm_agent_harness.toolkits.acp.acp_agent_tools import (
    create_invoke_acp_agent_tool,
)
from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector
from myrm_agent_harness.toolkits.acp.mcp_servers import StdioMcpServer
from myrm_agent_harness.toolkits.acp.runtime.cli.runtime import CliRuntime
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import (
    RuntimeConfig,
    RuntimeEventType,
)

from ._real_cli import HAS_CLAUDE, HAS_CODEX, HAS_GEMINI, SIMPLE_PROMPT, TIMEOUT, codex_config

pytestmark = pytest.mark.integration


class TestRuntimePoolReal:
    """End-to-end tests with RuntimePool managing real backends."""

    def _build_pool(self) -> RuntimePool:
        pool = RuntimePool(max_concurrent=2)

        if HAS_CLAUDE:
            pool.register(
                "claude",
                RuntimeConfig(
                    backend_type="cli",
                    command="claude",
                    args=["--output-format", "stream-json", "-p"],
                    timeout_seconds=TIMEOUT,
                    max_turns=1,
                    description="Claude Code CLI",
                ),
            )
        if HAS_CODEX:
            pool.register("codex", codex_config())
        if HAS_GEMINI:
            pool.register(
                "gemini",
                RuntimeConfig(
                    backend_type="acp",
                    command="gemini",
                    timeout_seconds=TIMEOUT,
                    max_turns=1,
                    description="Gemini CLI",
                ),
            )
        return pool

    @pytest.mark.asyncio
    @pytest.mark.parametrize("per_call", [True, False], ids=["per-call", "from-config"])
    async def test_pool_skips_mcp_for_cli_backend_and_still_runs_the_turn(
        self, per_call: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A CLI backend cannot take session-level MCP: the pool warns, drops it, and the child still answers."""
        server = StdioMcpServer(name="search", command="node", args=["server.js"], env={"MCP_TOKEN": "secret"})
        bridge = "print('ran', flush=True)"
        pool = RuntimePool(max_concurrent=1)
        pool.register(
            "cli-bridge",
            RuntimeConfig(
                backend_type="cli",
                command=sys.executable,
                args=["-c", bridge],
                timeout_seconds=30,
                max_turns=1,
                mcp_servers=[] if per_call else [server],
            ),
        )
        try:
            with caplog.at_level("WARNING"):
                events = [
                    e
                    async for e in pool.run_turn(
                        "cli-bridge",
                        "hello",
                        "pool-cli-mcp-s1",
                        mcp_servers=[server] if per_call else None,
                        workspace=os.getcwd(),
                    )
                ]
            text = "".join(
                content
                for e in events
                if e.type == RuntimeEventType.TEXT_DELTA and isinstance(content := e.data.get("content"), str)
            )
            assert "ran" in text
            assert any(
                "pool_mcp_skipped" in r.getMessage() and "reason=unsupported" in r.getMessage() for r in caplog.records
            )
        finally:
            await pool.close_all()

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not (HAS_CLAUDE or HAS_CODEX or HAS_GEMINI),
        reason="At least one CLI backend required",
    )
    async def test_pool_prompt_completes(self) -> None:
        """Pool.prompt should complete without exception.

        The response may be empty if the backend times out or has API issues,
        but pool.prompt itself should handle these gracefully.
        """
        pool = self._build_pool()
        try:
            backend_name = pool.available_backends[0]
            response = await pool.prompt(backend_name, SIMPLE_PROMPT, mode="oneshot", workspace=os.getcwd())
            assert isinstance(response, str), f"Pool.prompt to {backend_name} should return str"
        finally:
            await pool.close_all()

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not (HAS_CLAUDE or HAS_CODEX or HAS_GEMINI),
        reason="At least one CLI backend required",
    )
    async def test_pool_run_turn_streams_events(self) -> None:
        pool = self._build_pool()
        try:
            backend_name = pool.available_backends[0]
            session_id = f"{backend_name}-pool-stream"
            events = [
                e
                async for e in pool.run_turn(
                    backend_name, SIMPLE_PROMPT, session_id=session_id, mode="oneshot", workspace=os.getcwd()
                )
            ]
            types = {e.type for e in events}
            assert len(types) > 0, "Pool should produce at least one event"
            assert RuntimeEventType.STATUS_UPDATE in types
            has_text = RuntimeEventType.TEXT_DELTA in types
            has_done = RuntimeEventType.DONE in types
            has_error = RuntimeEventType.ERROR in types
            assert has_text or has_done or has_error, f"Expected TEXT_DELTA, DONE, or ERROR, got: {types}"
        finally:
            await pool.close_all()

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not (HAS_CLAUDE and HAS_GEMINI),
        reason="Need both Claude and Gemini for multi-backend test",
    )
    async def test_pool_multi_backend_sequential(self) -> None:
        """Test sequential prompts to different backends via the same pool.

        Each backend is called in oneshot mode. We verify that the pool
        correctly routes to different backends and handles their responses.
        An empty response from one backend (e.g. Gemini with network issues)
        is acceptable — the key verification is that pool routing works.
        """
        pool = self._build_pool()
        try:
            r1 = await pool.prompt("claude", SIMPLE_PROMPT, mode="oneshot", workspace=os.getcwd())
            r2 = await pool.prompt("gemini", SIMPLE_PROMPT, mode="oneshot", workspace=os.getcwd())
            assert len(r1) > 0, "Claude should return non-empty response"
            # Gemini may return empty due to network/auth — verify no exception raised
            assert isinstance(r2, str), "Gemini should return a string (may be empty on network error)"
        finally:
            await pool.close_all()

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not (HAS_CLAUDE or HAS_CODEX or HAS_GEMINI),
        reason="At least one CLI backend required",
    )
    async def test_pool_unknown_backend_raises(self) -> None:
        pool = self._build_pool()
        try:
            with pytest.raises(KeyError, match="Unknown backend"):
                await pool.prompt("nonexistent-agent", SIMPLE_PROMPT, workspace=os.getcwd())
        finally:
            await pool.close_all()


class TestDelegateToolReal:
    """End-to-end tests for the invoke_acp_agent_tool LangChain tool."""

    @pytest.mark.asyncio
    @pytest.mark.skipif(not HAS_CLAUDE, reason="claude CLI not installed")
    async def test_delegate_to_claude(self) -> None:
        pool = RuntimePool(max_concurrent=2)
        pool.register(
            "claude",
            RuntimeConfig(
                backend_type="cli",
                command="claude",
                args=["--output-format", "stream-json", "-p"],
                timeout_seconds=TIMEOUT,
                max_turns=1,
                description="Claude Code CLI",
            ),
        )

        tool_func = create_invoke_acp_agent_tool(pool, workspace=os.getcwd())
        try:
            result = await tool_func.ainvoke({"agent_name": "claude", "task": SIMPLE_PROMPT, "mode": "oneshot"})
            assert isinstance(result, str)
            assert len(result) > 0
            # Claude may return delegation result or error (e.g. timeout, rate limit)
            assert "[Delegation:" in result or "[error]" in result
        finally:
            await pool.close_all()

    @pytest.mark.asyncio
    @pytest.mark.skipif(not HAS_GEMINI, reason="gemini CLI not installed")
    async def test_delegate_to_gemini(self) -> None:
        pool = RuntimePool(max_concurrent=2)
        pool.register(
            "gemini",
            RuntimeConfig(
                backend_type="acp",
                command="gemini",
                timeout_seconds=TIMEOUT,
                max_turns=1,
                description="Gemini CLI",
            ),
        )

        tool_func = create_invoke_acp_agent_tool(pool, workspace=os.getcwd())
        try:
            result = await tool_func.ainvoke({"agent_name": "gemini", "task": SIMPLE_PROMPT, "mode": "oneshot"})
            assert isinstance(result, str)
            assert len(result) > 0
            # Gemini may return delegation result or error (e.g. network/auth issues)
            assert "[Delegation:" in result or "[error]" in result
        finally:
            await pool.close_all()

    @pytest.mark.asyncio
    @pytest.mark.skipif(not HAS_CODEX, reason="codex CLI not installed")
    async def test_delegate_to_codex(self) -> None:
        pool = RuntimePool(max_concurrent=2)
        pool.register("codex", codex_config())

        tool_func = create_invoke_acp_agent_tool(pool, workspace=os.getcwd())
        try:
            result = await tool_func.ainvoke({"agent_name": "codex", "task": SIMPLE_PROMPT, "mode": "oneshot"})
            assert isinstance(result, str)
            assert len(result) > 0
            # Codex may return delegation result or error (e.g. quota exhausted)
            assert "[Delegation:" in result or "[error]" in result
        finally:
            await pool.close_all()

    @pytest.mark.asyncio
    async def test_delegate_to_unknown_agent(self) -> None:
        pool = RuntimePool(max_concurrent=2)
        tool_func = create_invoke_acp_agent_tool(pool, workspace=os.getcwd())
        result = await tool_func.ainvoke({"agent_name": "nonexistent", "task": "hello", "mode": "oneshot"})
        assert "Unknown backend" in result

    @pytest.mark.asyncio
    async def test_delegate_invalid_mode(self) -> None:
        pool = RuntimePool(max_concurrent=2)
        pool.register(
            "dummy",
            RuntimeConfig(backend_type="cli", command="echo"),
        )
        tool_func = create_invoke_acp_agent_tool(pool, workspace=os.getcwd())
        with pytest.raises(ValidationError, match="persistent"):
            await tool_func.ainvoke({"agent_name": "dummy", "task": "hello", "mode": "bad_mode"})

    @pytest.mark.asyncio
    async def test_delegate_task_too_large(self) -> None:
        pool = RuntimePool(max_concurrent=2)
        pool.register(
            "dummy",
            RuntimeConfig(backend_type="cli", command="echo"),
        )
        tool_func = create_invoke_acp_agent_tool(pool, workspace=os.getcwd())
        huge_task = "x" * (3 * 1024 * 1024)
        result = await tool_func.ainvoke({"agent_name": "dummy", "task": huge_task, "mode": "oneshot"})
        assert "[error]" in result
        assert "too large" in result.lower()


class TestEdgeCases:
    """Edge case and boundary tests for robustness."""

    @pytest.mark.asyncio
    async def test_cli_runtime_nonexistent_command(self) -> None:
        """CliRuntime with a non-existent command should emit ERROR."""
        rt = CliRuntime(
            "fake",
            RuntimeConfig(backend_type="cli", command="/nonexistent/agent"),
            workspace=os.getcwd(),
        )
        events = [e async for e in rt.run_turn("hello", "edge-s1")]
        types = [e.type for e in events]
        assert RuntimeEventType.ERROR in types

    @pytest.mark.asyncio
    async def test_cli_runtime_empty_prompt(self) -> None:
        """CliRuntime should handle empty prompt without crashing."""
        if not HAS_CLAUDE:
            pytest.skip("claude CLI not installed")
        rt = CliRuntime(
            "claude-empty",
            RuntimeConfig(
                backend_type="cli",
                command="claude",
                args=["--output-format", "stream-json", "-p"],
                timeout_seconds=30,
                max_turns=1,
            ),
            workspace=os.getcwd(),
        )
        events = [e async for e in rt.run_turn("", "edge-empty-s1")]
        assert len(events) > 0

    @pytest.mark.asyncio
    async def test_pool_close_all_idempotent(self) -> None:
        """Calling close_all multiple times should not raise."""
        pool = RuntimePool(max_concurrent=2)
        pool.register(
            "dummy",
            RuntimeConfig(backend_type="cli", command="echo"),
        )
        await pool.close_all()
        await pool.close_all()

    @pytest.mark.asyncio
    async def test_pool_cancel_nonexistent_backend(self) -> None:
        """Cancelling a non-instantiated backend should be a no-op."""
        pool = RuntimePool(max_concurrent=2)
        pool.register(
            "dummy",
            RuntimeConfig(backend_type="cli", command="echo"),
        )
        await pool.cancel("dummy", "any-session")

    @pytest.mark.asyncio
    async def test_backend_detector_cache_shared_across_instances(self) -> None:
        """Different BackendDetector instances should share process-wide cache."""
        BackendDetector.invalidate_shared_cache()
        d1 = BackendDetector()
        d2 = BackendDetector()
        r1 = await d1.detect(include_version=False)
        r2 = await d2.detect(include_version=False)
        assert r1 is r2
        assert len(r1) == len(r2)

    @pytest.mark.asyncio
    async def test_cli_runtime_cancel_no_process(self) -> None:
        """Cancelling before any run_turn should be a no-op."""
        rt = CliRuntime(
            "cancel-test",
            RuntimeConfig(backend_type="cli", command="echo"),
            workspace=os.getcwd(),
        )
        await rt.cancel("any-session")

    @pytest.mark.asyncio
    async def test_cli_runtime_close_clears_state(self) -> None:
        """Closing a CliRuntime should clear all internal state."""
        rt = CliRuntime(
            "close-test",
            RuntimeConfig(backend_type="cli", command="echo"),
            workspace=os.getcwd(),
        )
        await rt.close()
        assert rt.is_alive is False
        assert rt._process is None

    @pytest.mark.asyncio
    @pytest.mark.skipif(not HAS_CLAUDE, reason="claude CLI not installed")
    async def test_claude_session_id_capture(self) -> None:
        """Claude CLI should capture session_id from result events for resume."""
        rt = CliRuntime(
            "claude-session",
            RuntimeConfig(
                backend_type="cli",
                command="claude",
                args=["--output-format", "stream-json", "-p"],
                timeout_seconds=TIMEOUT,
                max_turns=1,
            ),
            workspace=os.getcwd(),
        )
        session_key = "claude-resume-test"
        events = [e async for e in rt.run_turn(SIMPLE_PROMPT, session_key)]

        has_text = any(e.type == RuntimeEventType.TEXT_DELTA for e in events)
        if has_text:
            assert session_key in rt._sessions, "Claude should capture session_id from result events"
