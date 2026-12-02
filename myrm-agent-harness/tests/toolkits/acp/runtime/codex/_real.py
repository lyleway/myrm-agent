"""Running a real ``codex app-server`` against a scripted model the way the server runs it: through a ``RuntimePool``.

Codex finds its model API in its own ``config.toml`` (under an isolated ``CODEX_HOME``), so no login, no network and no
billed model are involved. The agent is registered with the type ``cli``, which the pool runs over the transport the
agent's contract names (the app server).
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from myrm_agent_harness.toolkits.acp.client_identity import ClientIdentity
from myrm_agent_harness.toolkits.acp.context_brief import HistoryProvider
from myrm_agent_harness.toolkits.acp.mcp_servers import McpServerConfig, StdioMcpServer
from myrm_agent_harness.toolkits.acp.runtime.codex.connection import AppServerConnection, server_environment
from myrm_agent_harness.toolkits.acp.runtime.codex.rpc import Notification
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import (
    AcpError,
    AcpErrorCode,
    CliSessionStore,
    PermissionBroker,
    PermissionMode,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
)
from tests.toolkits.acp._fake_model_apis import FakeResponsesApi, ToolCall
from tests.toolkits.acp.cli_contract import cli_binary

NAME = "codex"
PROMPT = "do the scripted work"
STUB_KEY = "stub-key"
TURN_SECONDS = 90

_RETRY_OFF = "request_max_retries = 0\nstream_max_retries = 0\n"


def codex_config_toml(base_url: str, *, retries: int | None = 0, builtin: bool = False) -> str:
    """The ``config.toml`` that makes Codex's only model API ``base_url``.

    ``retries`` is the provider's request and stream retry count (``None``: the CLI's defaults). ``builtin`` keeps
    Codex's own OpenAI provider and only moves its endpoint, so a login is what authenticates the requests.
    """
    if builtin:
        return f'openai_base_url = "{base_url}/v1"\nmodel = "stub-model"\n'
    retry_settings = _RETRY_OFF if retries == 0 else ""
    return (
        'model_provider = "stub"\nmodel = "stub-model"\n\n'
        '[model_providers.stub]\nname = "stub"\n'
        f'base_url = "{base_url}/v1"\nenv_key = "STUB_KEY"\nwire_api = "responses"\n{retry_settings}'
    )


def write_codex_home(root: Path, base_url: str, *, retries: int | None = 0, builtin: bool = False) -> dict[str, str]:
    """An isolated home whose only model API is ``base_url``; returns the environment that makes Codex use it."""
    home = root / "home"
    codex_home = home / ".codex"
    codex_home.mkdir(parents=True)
    (codex_home / "config.toml").write_text(codex_config_toml(base_url, retries=retries, builtin=builtin))
    return {"HOME": str(home), "CODEX_HOME": str(codex_home), "STUB_KEY": STUB_KEY}


def codex_pool(
    env: dict[str, str],
    *,
    mode: PermissionMode = "safe",
    store: CliSessionStore | None = None,
    mcp_servers: Sequence[McpServerConfig] | None = None,
    timeout_seconds: int = TURN_SECONDS,
) -> RuntimePool:
    pool = RuntimePool(max_concurrent=1, cli_session_store=store)
    pool.register(
        NAME,
        RuntimeConfig(
            backend_type="cli",
            command=cli_binary("codex"),
            auth_mode="api_key",
            env=env,
            timeout_seconds=timeout_seconds,
            permission_mode=mode,
            mcp_servers=mcp_servers or [],
        ),
    )
    return pool


def echo_mcp_server() -> McpServerConfig:
    return StdioMcpServer(
        name="echo",
        command=sys.executable,
        args=[str(Path(__file__).parents[2] / "_echo_mcp_server.py")],
    )


async def open_connection(
    command: str, env: Mapping[str, str], workspace: Path, client: ClientIdentity | None = None
) -> AppServerConnection:
    """A greeted server process opened the way the runtime opens one before a turn, to look at the connection itself."""

    async def unanswered(method: str, params: Mapping[str, object]) -> Mapping[str, object]:
        return {}

    def ignored(notification: Notification) -> None:
        return None

    config = RuntimeConfig(backend_type="app_server", command=command, env=dict(env), client=client or ClientIdentity())
    safe_env, api_key = server_environment(NAME, config, command)
    return await AppServerConnection.open(
        [command, "app-server"],
        env=safe_env,
        cwd=str(workspace),
        on_server_request=unanswered,
        observe=ignored,
        api_key=api_key,
        client=config.client,
    )


async def run_turn(
    pool: RuntimePool,
    workspace: Path,
    *,
    prompt: str = PROMPT,
    session_id: str = "chat-1",
    broker: PermissionBroker | None = None,
    images: list[str] | None = None,
    roots: Sequence[str] | None = None,
    history: HistoryProvider | None = None,
    mcp_servers: Sequence[McpServerConfig] | None = None,
) -> list[RuntimeEvent]:
    return [
        event
        async for event in pool.run_turn(
            NAME,
            prompt,
            session_id,
            workspace=str(workspace),
            permissions=broker,
            images=images,
            roots=roots,
            history=history,
            mcp_servers=mcp_servers,
        )
    ]


async def scripted_turn(
    tmp_path: Path,
    workspace: Path,
    calls: list[ToolCall],
    *,
    mode: PermissionMode = "safe",
    broker: PermissionBroker | None = None,
    final_text: str = "finished",
    config: str = "",
    roots: list[str] | None = None,
) -> tuple[list[RuntimeEvent], FakeResponsesApi]:
    """One turn of ``calls`` against a real server; ``config`` is what the user's own ``config.toml`` also says."""
    async with FakeResponsesApi(calls=calls, final_text=final_text) as api:
        env = write_codex_home(tmp_path, api.base_url)
        with (Path(env["CODEX_HOME"]) / "config.toml").open("a") as user_config:
            user_config.write(config)
        pool = codex_pool(env, mode=mode)
        try:
            events = await run_turn(pool, workspace, broker=broker, roots=roots)
        finally:
            await pool.close_all()
    return events, api


def types_of(events: list[RuntimeEvent]) -> list[RuntimeEventType]:
    return [event.type for event in events]


def text_of(events: list[RuntimeEvent]) -> str:
    return "".join(str(e.data["content"]) for e in events if e.type is RuntimeEventType.TEXT_DELTA)


def errors_of(events: list[RuntimeEvent]) -> list[RuntimeEvent]:
    return [event for event in events if event.type is RuntimeEventType.ERROR]


def failure_of(event: RuntimeEvent) -> AcpError:
    """The failure an error event carries."""
    failure = event.data["error"]
    assert isinstance(failure, AcpError)
    return failure


def error_code_of(events: list[RuntimeEvent]) -> AcpErrorCode:
    """The code of the one error a failed turn ends with."""
    (error,) = errors_of(events)
    return failure_of(error).code


def statuses_of(events: list[RuntimeEvent]) -> list[str]:
    """The ``status`` of every status update of a turn, in order."""
    return [str(e.data["status"]) for e in events if e.type is RuntimeEventType.STATUS_UPDATE]


def failed_tool_results(events: list[RuntimeEvent]) -> list[RuntimeEvent]:
    return [e for e in events if e.type is RuntimeEventType.TOOL_RESULT and e.data["is_error"]]


def ended_cleanly(events: list[RuntimeEvent]) -> bool:
    return not errors_of(events) and types_of(events)[-1] is RuntimeEventType.DONE


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def pid_gone(pid: int) -> bool:
    """Whether process ``pid`` is gone, given a few seconds to be reaped."""
    for _ in range(100):
        if not pid_alive(pid):
            return True
        await asyncio.sleep(0.05)
    return False
