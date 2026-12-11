"""The check of an external agent judges its saved entry the way a turn does.

An ACP agent is judged by the preflight, which is replaced by a double that returns a fixed verdict, so each test reads
what the endpoint makes of that verdict. A command-line agent is judged by its command alone: found on the PATH, and the
version it prints. A deployment that does not run the agent refuses it before anything is started.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.api.delegation import PreflightOutcome, PreflightResult

from app.config.deploy_mode import get_deploy_mode
from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing
from tests.support.minimal_app import build_minimal_app

_URL = "/api/v1/channels/manage/external-agents/test"
_PREFLIGHT = "myrm_agent_harness.api.delegation.preflight"
_KIMI_ENTRY = {"name": "kimi-code", "command": "kimi", "type": "acp"}

app = build_minimal_app(preset="channels_local")


@asynccontextmanager
async def _noop_lifespan(_app: object) -> AsyncIterator[None]:
    yield


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("HOME", str(tmp_path))
    original_lifespan = app.router.lifespan_context
    app.router.lifespan_context = _noop_lifespan
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.router.lifespan_context = original_lifespan


@pytest.fixture(autouse=True)
def _restore_deploy_mode() -> Iterator[None]:
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


def _sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOY_MODE", "sandbox")
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


class TestAnAcpAgentIsJudgedByItsPreflight:
    def test_an_agent_that_can_take_a_turn_is_ready_with_the_version_it_says(self, client: TestClient) -> None:
        verdict = PreflightResult(PreflightOutcome.READY, agent_version="2.9.1")
        with patch(_PREFLIGHT, new=AsyncMock(return_value=verdict)) as preflight:
            response = client.post(_URL, json=_KIMI_ENTRY)

        assert response.status_code == 200
        assert response.json() == {"ok": True, "message": "The agent can take a turn here", "agentVersion": "2.9.1"}
        config, name = preflight.call_args.args
        assert (config.backend_type, config.command, name) == ("acp", "kimi", "kimi-code")

    def test_a_refused_agent_gives_its_reason_and_the_sign_in_it_declares(self, client: TestClient) -> None:
        verdict = PreflightResult(
            PreflightOutcome.NOT_LOGGED_IN,
            agent_version="2.9.1",
            sign_in_command=("kimi", "acp", "--login"),
            message="The agent needs its login before it opens a session",
        )
        with patch(_PREFLIGHT, new=AsyncMock(return_value=verdict)):
            response = client.post(_URL, json=_KIMI_ENTRY)

        assert response.json() == {
            "ok": False,
            "message": "The agent needs its login before it opens a session",
            "reason": "NOT_LOGGED_IN",
            "agentVersion": "2.9.1",
            "loginCommand": "kimi acp --login",
        }

    def test_the_saved_settings_of_the_entry_reach_the_preflight(self, client: TestClient) -> None:
        entry = {
            **_KIMI_ENTRY,
            "args": ["--model", "k2"],
            "env": {"MY_FLAG": "1"},
            "permissionMode": "allow_all",
            "authMode": "api_key",
        }
        with patch(_PREFLIGHT, new=AsyncMock(return_value=PreflightResult(PreflightOutcome.READY))) as preflight:
            client.post(_URL, json=entry)

        config, _ = preflight.call_args.args
        assert (config.args, config.env, config.permission_mode, config.auth_mode) == (
            ["--model", "k2"],
            {"MY_FLAG": "1"},
            "allow_all",
            "api_key",
        )

    def test_a_disabled_entry_is_judged_too(self, client: TestClient) -> None:
        with patch(_PREFLIGHT, new=AsyncMock(return_value=PreflightResult(PreflightOutcome.READY))) as preflight:
            response = client.post(_URL, json={**_KIMI_ENTRY, "enabled": False})

        assert response.json()["ok"] is True
        preflight.assert_awaited_once()

    def test_an_entry_whose_account_cannot_exist_is_unusable_and_nothing_is_started(self, client: TestClient) -> None:
        with patch(_PREFLIGHT, new=AsyncMock()) as preflight:
            response = client.post(_URL, json={**_KIMI_ENTRY, "account": "../escape"})

        assert response.json()["reason"] == "UNUSABLE"
        preflight.assert_not_awaited()


class TestASandboxRefusesWhatItDoesNotRun:
    def test_an_agent_the_sandbox_does_not_run_is_refused_before_anything_starts(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _sandbox(monkeypatch)
        with patch(_PREFLIGHT, new=AsyncMock()) as preflight:
            response = client.post(_URL, json=_KIMI_ENTRY)

        assert response.json() == {
            "ok": False,
            "message": "kimi is not run in this deployment",
            "reason": "BLOCKED_IN_DEPLOYMENT",
        }
        preflight.assert_not_awaited()


class TestACommandLineAgentIsJudgedByItsCommand:
    def test_a_command_not_on_the_path_is_not_found(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", "")

        with patch(_PREFLIGHT, new=AsyncMock()) as preflight:
            response = client.post(_URL, json={"name": "tool", "command": "no-such-agent-command", "type": "cli"})

        assert response.json() == {
            "ok": False,
            "message": "Command 'no-such-agent-command' not found in PATH",
            "reason": "NOT_FOUND",
        }
        preflight.assert_not_awaited()

    @pytest.mark.skipif(sys.platform == "win32", reason="the stand-in command is a shell script")
    def test_a_command_found_on_the_path_reports_the_version_it_prints(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tool = tmp_path / "tool"
        tool.write_text("#!/bin/sh\necho 'tool 1.2.3'\n", encoding="utf-8")
        tool.chmod(0o755)
        monkeypatch.setenv("PATH", str(tmp_path))

        response = client.post(_URL, json={"name": "tool", "command": "tool", "type": "cli"})

        body = response.json()
        assert (body["ok"], body["agentVersion"]) == (True, "tool 1.2.3")
        assert body["message"] == f"Found at {tool} (tool 1.2.3)"
        assert "reason" not in body
