"""Real integration tests for ACP module with live CLI backends.

These tests spawn actual agent processes (Claude Code per turn, Codex over its app server, Gemini over ACP)
and verify end-to-end event parsing, session management, and pool routing.

Requirements:
- claude, codex, gemini CLIs installed and in PATH
- Valid API keys configured in environment
- Network access for LLM API calls

Mark: @pytest.mark.integration — skipped unless --run-integration flag is passed.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Unpack

import pytest

from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector
from myrm_agent_harness.toolkits.acp.runtime.acp.runtime import AcpRuntime
from myrm_agent_harness.toolkits.acp.runtime.cli.runtime import CliRuntime
from myrm_agent_harness.toolkits.acp.runtime.codex import CodexRuntime
from myrm_agent_harness.toolkits.acp.types import (
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
)

from ._real_cli import HAS_CLAUDE, HAS_CODEX, HAS_GEMINI, SIMPLE_PROMPT, TIMEOUT, codex_config
from ._runtime_config import RuntimeConfigOverrides

skip_no_claude = pytest.mark.skipif(not HAS_CLAUDE, reason="claude CLI not installed")
skip_no_codex = pytest.mark.skipif(not HAS_CODEX, reason="codex CLI not installed")
skip_no_gemini = pytest.mark.skipif(not HAS_GEMINI, reason="gemini CLI not installed")

pytestmark = pytest.mark.integration

_CLAUDE_ENV_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_")


def _claude_credentials() -> dict[str, str]:
    """What a host injects for Claude Code: a delegated CLI does not inherit provider keys from its parent."""
    return {key: value for key, value in os.environ.items() if key.startswith(_CLAUDE_ENV_PREFIXES)}


def _claude_can_answer() -> bool:
    """Whether a turn gets an answer: an injected key, or the login of the CLI itself."""
    if _claude_credentials():
        return True
    status = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, timeout=30, check=False)
    try:
        return json.loads(status.stdout).get("loggedIn") is True
    except json.JSONDecodeError:
        return False


@pytest.fixture(scope="module")
def claude_can_answer() -> None:
    if not _claude_can_answer():
        pytest.skip("claude answers only with a login of its own or ANTHROPIC_* variables in the environment")


# ── BackendDetector ─────────────────────────────────────────────────────


class TestBackendDetectorReal:
    """Live detection of installed CLI backends."""

    @pytest.mark.asyncio
    async def test_detect_finds_installed_backends(self) -> None:
        detector = BackendDetector()
        results = await detector.detect(include_version=True)

        found_names = {r.name for r in results}

        if HAS_CLAUDE:
            assert "claude" in found_names
        if HAS_CODEX:
            assert "codex" in found_names
        if HAS_GEMINI:
            assert "gemini" in found_names

        for r in results:
            assert r.path
            assert os.path.isfile(r.path)

    @pytest.mark.asyncio
    async def test_detect_extracts_versions(self) -> None:
        detector = BackendDetector()
        results = await detector.detect(include_version=True)

        for r in results:
            assert r.version is not None, f"{r.name} version should not be None"
            assert len(r.version) > 0, f"{r.name} version should not be empty"

    @pytest.mark.asyncio
    async def test_cache_and_invalidate(self) -> None:
        detector = BackendDetector()
        first = await detector.detect(include_version=False)
        second = await detector.detect(include_version=False)
        assert first is second

        detector.invalidate_cache()
        third = await detector.detect(include_version=False)
        assert third is not first
        assert len(third) == len(first)


# ── Claude CLI ──────────────────────────────────────────────────────────


@skip_no_claude
class TestClaudeCliReal:
    """Live tests against Claude Code CLI."""

    def _make_config(self, **overrides: Unpack[RuntimeConfigOverrides]) -> RuntimeConfig:
        defaults: RuntimeConfigOverrides = {
            "command": "claude",
            "args": ["--output-format", "stream-json", "-p"],
            "timeout_seconds": TIMEOUT,
            "max_turns": 1,
        }
        credentials = _claude_credentials()
        if credentials:
            defaults["env"] = credentials
            defaults["auth_mode"] = "api_key"
        defaults.update(overrides)
        return RuntimeConfig(backend_type="cli", **defaults)

    @pytest.mark.usefixtures("claude_can_answer")
    @pytest.mark.asyncio
    async def test_basic_prompt_returns_text(self) -> None:
        rt = CliRuntime("claude-test", self._make_config(), workspace=os.getcwd())
        events: list[RuntimeEvent] = []

        async for event in rt.run_turn(SIMPLE_PROMPT, "claude-real-s1"):
            events.append(event)

        types = [e.type for e in events]
        assert RuntimeEventType.TEXT_DELTA in types, f"Expected TEXT_DELTA, got: {types}"
        assert RuntimeEventType.DONE in types, f"Expected DONE, got: {types}"

        text = "".join(
            content
            for e in events
            if e.type == RuntimeEventType.TEXT_DELTA and isinstance(content := e.data.get("content"), str)
        )
        assert len(text) > 0, "Should receive non-empty text response"

    @pytest.mark.usefixtures("claude_can_answer")
    @pytest.mark.asyncio
    async def test_usage_events_present(self) -> None:
        rt = CliRuntime("claude-usage", self._make_config(), workspace=os.getcwd())
        events = [e async for e in rt.run_turn(SIMPLE_PROMPT, "claude-usage-s1")]

        usage_events = [e for e in events if e.type == RuntimeEventType.USAGE_UPDATE]
        assert len(usage_events) > 0, "Claude should emit usage events"

        for ue in usage_events:
            assert "input_tokens" in ue.data
            assert "output_tokens" in ue.data

    @pytest.mark.asyncio
    async def test_status_update_at_start(self) -> None:
        rt = CliRuntime("claude-status", self._make_config(), workspace=os.getcwd())
        events = [e async for e in rt.run_turn(SIMPLE_PROMPT, "claude-status-s1")]

        status_events = [e for e in events if e.type == RuntimeEventType.STATUS_UPDATE]
        assert len(status_events) > 0, "Should emit STATUS_UPDATE at start"
        assert status_events[0].data["status"] == "starting"


# ── Codex over its app server ───────────────────────────────────────────


@skip_no_codex
class TestCodexAppServerReal:
    """Live tests against Codex, which the runtime drives over ``codex app-server``.

    The launch args come from the agent's contract and the approval policy and sandbox are set with every turn, so the
    config carries neither.
    """

    @pytest.mark.asyncio
    async def test_basic_prompt_produces_events(self) -> None:
        """Codex should produce a turn the runtime translates.

        With valid API quota: TEXT_DELTA + DONE.
        With exhausted quota: ERROR (rate_limited) — still validates the translation.
        """
        rt = CodexRuntime("codex-test", codex_config(), workspace=os.getcwd())
        try:
            events = [e async for e in rt.run_turn(SIMPLE_PROMPT, "codex-real-s1")]
        finally:
            await rt.close()

        types = [e.type for e in events]
        assert len(types) > 0, "Codex should produce at least one event"
        assert RuntimeEventType.STATUS_UPDATE in types, "Should emit STATUS_UPDATE at start"

        has_text = RuntimeEventType.TEXT_DELTA in types
        has_error = RuntimeEventType.ERROR in types
        has_done = RuntimeEventType.DONE in types
        assert has_text or has_error or has_done, f"Expected TEXT_DELTA, ERROR, or DONE, got: {types}"

    @pytest.mark.asyncio
    async def test_every_event_belongs_to_the_session_of_the_turn(self) -> None:
        """Verify the event stream is well formed regardless of API quota."""
        rt = CodexRuntime("codex-parse", codex_config(), workspace=os.getcwd())
        try:
            events = [e async for e in rt.run_turn(SIMPLE_PROMPT, "codex-parse-s1")]
        finally:
            await rt.close()

        for event in events:
            assert event.type in RuntimeEventType.__members__.values()
            assert event.session_id == "codex-parse-s1"
            assert isinstance(event.data, dict)


# ── Gemini over ACP ─────────────────────────────────────────────────────


@skip_no_gemini
class TestGeminiAcpReal:
    """Live tests against Gemini, which the runtime drives over ACP (``gemini --acp``).

    The launch args come from the agent's contract, so the config carries none.
    """

    def _make_runtime(self, name: str) -> AcpRuntime:
        config = RuntimeConfig(backend_type="acp", command="gemini", timeout_seconds=TIMEOUT, max_turns=1)
        return AcpRuntime(name, config, workspace=os.getcwd())

    @pytest.mark.asyncio
    async def test_basic_prompt_produces_events(self) -> None:
        """Gemini should produce parseable events.

        With valid auth/network: TEXT_DELTA + DONE.
        With network/auth issues: ERROR — still validates runtime lifecycle.
        """
        rt = self._make_runtime("gemini-test")
        events = [e async for e in rt.run_turn(SIMPLE_PROMPT, "gemini-real-s1")]

        types = [e.type for e in events]
        assert len(types) > 0, "Gemini should produce at least one event"
        assert RuntimeEventType.STATUS_UPDATE in types, "Should emit STATUS_UPDATE at start"

        has_text = RuntimeEventType.TEXT_DELTA in types
        has_error = RuntimeEventType.ERROR in types
        has_done = RuntimeEventType.DONE in types
        assert has_text or has_error or has_done, f"Expected TEXT_DELTA, ERROR, or DONE, got: {types}"

    @pytest.mark.asyncio
    async def test_gemini_event_validation(self) -> None:
        """Verify all events have correct structure regardless of API status."""
        rt = self._make_runtime("gemini-validate")
        events = [e async for e in rt.run_turn(SIMPLE_PROMPT, "gemini-validate-s1")]

        for event in events:
            assert event.type in RuntimeEventType.__members__.values()
            assert event.session_id == "gemini-validate-s1"
            assert isinstance(event.data, dict)


# ── RuntimePool ─────────────────────────────────────────────────────────


# ── invoke_acp_agent_tool tool ──────────────────────────────────────────────


# ── Edge Cases ──────────────────────────────────────────────────────────
