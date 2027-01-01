"""API tests for /external-agents install SSE (WeSight #1)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.security.auth.identity import LOCAL_USER_ID
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="external_agents")


@dataclass(frozen=True, slots=True)
class _FakeIdentity:
    user_id: str = LOCAL_USER_ID
    auth_source: str = "loopback"
    loopback: bool = True
    client_ip: str = "127.0.0.1"


@pytest.fixture(autouse=True)
def _bypass_auth() -> None:
    with patch("app.middleware.auth.resolve_identity", return_value=_FakeIdentity()):
        yield


@asynccontextmanager
async def _noop_lifespan(_app: object) -> AsyncIterator[None]:
    yield


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("HOME", str(tmp_path))
    for var in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(var, raising=False)
    original = app.router.lifespan_context
    app.router.lifespan_context = _noop_lifespan
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.router.lifespan_context = original


def _collect_sse_events(response) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for line in response.iter_lines():
        if not line or not line.startswith("data: "):
            continue
        events.append(json.loads(line[6:]))
    return events


def test_external_agent_auth_status(client: TestClient) -> None:
    """GET /auth/status returns known backends without error."""
    resp = client.get("/api/v1/external-agents/auth/status")
    assert resp.status_code == 200
    body = resp.json()
    assert "backends" in body
    names = {b["backend"] for b in body["backends"]}
    assert {"claude", "codex", "gemini"}.issubset(names)


def test_external_agent_install_unknown_backend_streams_error(
    client: TestClient,
) -> None:
    """An unknown backend ends in an error event, never in a success."""
    with client.stream("POST", "/api/v1/external-agents/install/not-a-backend") as resp:
        assert resp.status_code == 200
        events = _collect_sse_events(resp)

    errors = [e.get("message") for e in events if e.get("type") == "error"]
    assert any(isinstance(m, str) and "Unknown backend" in m for m in errors)
    assert not any(e.get("type") == "success" for e in events)


def test_external_agent_install_failure_is_an_error_not_a_success(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the toolchain cannot produce a working CLI the stream says so and sends no success."""
    from myrm_agent_harness.toolkits.acp.toolchains import ToolchainError

    class FailingManager:
        async def install_backend(self, _backend: str) -> AsyncIterator[str]:
            yield "Installing @anthropic-ai/claude-code via npm..."
            raise ToolchainError("npm exited with code 1.\nnpm ERR! network request failed")

    monkeypatch.setattr("myrm_agent_harness.toolkits.acp.toolchains.IsolatedToolchainManager", FailingManager)

    with client.stream("POST", "/api/v1/external-agents/install/claude") as resp:
        events = _collect_sse_events(resp)

    assert [e["type"] for e in events] == ["progress", "error"]
    assert "network request failed" in str(events[-1]["message"])


def test_external_agent_install_invalidates_detection_even_when_it_fails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed install may still have left a CLI behind, so the next status read must look again."""
    from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector
    from myrm_agent_harness.toolkits.acp.toolchains import ToolchainError

    class FailingManager:
        async def install_backend(self, _backend: str) -> AsyncIterator[str]:
            raise ToolchainError("boom")
            yield  # pragma: no cover

    monkeypatch.setattr("myrm_agent_harness.toolkits.acp.toolchains.IsolatedToolchainManager", FailingManager)
    BackendDetector._cache_without_version = []
    BackendDetector._cache_without_version_at = 1e12

    with client.stream("POST", "/api/v1/external-agents/install/claude") as resp:
        _collect_sse_events(resp)

    assert BackendDetector._cache_without_version is None


def test_external_agent_install_claude_mocked_no_network(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install endpoint streams mocked toolchain progress (no real npm download)."""

    class FakeManager:
        async def install_backend(self, _backend: str) -> AsyncIterator[str]:
            yield "Mock: Node.js ready."
            yield "Mock: Successfully installed claude."

    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.acp.toolchains.IsolatedToolchainManager",
        FakeManager,
    )

    class FakeDetector:
        def invalidate_cache(self) -> None:
            pass

    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.acp.core.backend_detector.BackendDetector",
        FakeDetector,
    )

    with client.stream("POST", "/api/v1/external-agents/install/claude") as resp:
        assert resp.status_code == 200
        events = _collect_sse_events(resp)

    assert any(e.get("type") == "success" for e in events)
    messages = [e.get("message") for e in events if e.get("type") == "progress"]
    assert any("Mock: Successfully installed" in str(m) for m in messages)


def _status_rows(client: TestClient) -> dict[str, dict[str, object]]:
    detector = MagicMock()
    detector.detect = AsyncMock(return_value=[])
    with patch("myrm_agent_harness.toolkits.acp.core.backend_detector.BackendDetector", return_value=detector):
        body = client.get("/api/v1/external-agents/auth/status").json()
    return {row["backend"]: row for row in body["backends"]}


def test_status_names_the_npm_command_each_agent_is_installed_with(client: TestClient) -> None:
    rows = _status_rows(client)

    assert {name: row["installCommand"] for name, row in rows.items()} == {
        "claude": "npm install -g @anthropic-ai/claude-code",
        "codex": "npm install -g @openai/codex",
        "gemini": "npm install -g @google/gemini-cli",
        "kimi": "npm install -g @moonshot-ai/kimi-code",
        "opencode": "npm install -g @opencode/cli",
        "pi": "npm install -g @earendil-works/pi-coding-agent pi-acp@0.0.36",
        "qwen": "npm install -g @qwen-code/qwen-code",
    }


def test_status_names_both_packages_and_the_pinned_release_for_an_agent_with_an_adapter(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    from myrm_agent_harness.toolkits.acp.drivers import AcpAdapter, all_drivers, registry

    gemini = next(spec for spec in all_drivers() if spec.backend == "gemini")
    relay = replace(
        gemini,
        backend="relay",
        title="Relay",
        default_name="relay-agent",
        description="Test agent that speaks ACP through an adapter",
        npm_package="relay-agent-cli",
        acp_ask_mode=None,
        acp_no_ask_proof=True,
        adapter=AcpAdapter(package="relay-acp-bridge", version="1.2.3", executable="relay-acp"),
        minimum_version=(1, 0, 0),
    )
    monkeypatch.setattr(registry, "_REGISTRY", {**{spec.backend: spec for spec in all_drivers()}, "relay": relay})

    rows = _status_rows(client)

    assert rows["relay"]["installCommand"] == "npm install -g relay-agent-cli relay-acp-bridge@1.2.3"


@pytest.mark.parametrize("supported", [True, False])
def test_status_says_whether_this_host_installs_the_agents_itself(client: TestClient, supported: bool) -> None:
    with patch("myrm_agent_harness.toolkits.acp.toolchains.managed_install_supported", return_value=supported):
        rows = _status_rows(client)

    assert {row["managedInstall"] for row in rows.values()} == {supported}
