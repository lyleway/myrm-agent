"""Chrome LIVE Lane-C E2E: an MCP server that hangs at startup does not hold back the chats after the first.

An agent is bound to a healthy stdio MCP server and to one whose process starts and never answers ``initialize``
(an ``npx`` server stuck on the network behaves this way). Two real chats, each its own agent build, ask the model for
the healthy server's tool:

1. The first chat meets the hung start: the hung process is spawned, the build gives the server up, and the healthy
   tool still serves the turn.
2. The second chat must not wait through that start again: the pool refuses the hung server at once while a
   background probe retries it, the healthy tool serves the turn, and no hung process piles up.

The tool call and the closing words come from the real model. The refusal is read from the private backend's log,
because the pool's own branch writes it and no other path does. The PRIVATE namespace is ephemeral, so the saved
config, agent and chats are destroyed with the runtime at seal time.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import backend_log_path, snapshot_backend_log_offset, wait_e2e_provider_ready  # noqa: E402

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_skill_hooks_composer import drive_chat_turn  # noqa: E402
from tests.support.chrome_skill_hooks_live_e2e import SkillChat  # noqa: E402
from tests.support.chrome_skill_hooks_observe import completed_assistant_replies, stored_messages  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger  # noqa: E402

_HEALTHY_NAME = "e2e-minimal"
_HUNG_NAME = "e2e-hung"
_HEALTHY_STUB = Path(__file__).resolve().parents[1] / "support" / "e2e_minimal_stdio_mcp_server.py"
_PROBE_SKILL_ID = "content-distribution-pipeline"

# One attempt of the hung start lasts this long and the pool makes three. The first build waits through the pool's whole
# start budget for the server (24 s as measured), well inside the 45 s of silence the chat page tolerates before it
# treats a stream as dead.
_HUNG_CONNECT_TIMEOUT_SEC = 6.0

_PROMPT = (
    f"请调用 {_HEALTHY_NAME} MCP server 提供的 ping 工具。这是一个真实存在的 MCP 工具，"
    "必须真正调用它，禁止自己编造或用代码模拟。然后把工具返回的原始结果一字不差地告诉我，"
    "最后回复 OK。"
)

# Records its pid for the test, then never speaks MCP. It leaves with the backend that spawned it, or after a bound of
# its own, so an aborted run leaves nothing behind.
_HUNG_STUB_SOURCE = """\
import os
import sys
import time

with open(sys.argv[1], "a", encoding="utf-8") as spawned:
    spawned.write(f"{os.getpid()}\\n")
parent = os.getppid()
deadline = time.monotonic() + 900
while os.getppid() == parent and time.monotonic() < deadline:
    time.sleep(0.5)
"""

_AGENT_BOUND_JS = """((agentId) => {
  const bound = window.__myrmChatStore?.getState?.()?.agentConfig?.agentId ?? null;
  return { ready: bound === agentId, bound };
})"""

# The two shapes of "refused at once": the pool's deferral to a background probe, and its cooldown after a failure.
_REFUSED_AT_ONCE = re.compile(
    rf"MCP server '{_HUNG_NAME}' failed to connect, skipping: "
    r"MCP connection \w+ (?:is retried in the background after a slow failed start|in startup backoff cooldown)"
)
_START_GIVEN_UP = f"MCP server '{_HUNG_NAME}' failed to connect, skipping:"
# The private backend's log does not carry the info line that announces the probe's retry; the warning the probe logs
# when that retry fails is there, and the hung server never answers.
_PROBE_SETTLED = "[MCPStartupProbe] Background start of"

# MCP tools are named ``mcp__{server}__{tool}`` with the server component sanitized to underscores, and a failed call's
# step key ends in ``_error``. A successful call of the healthy server's tool is the proof it served the turn.
_HEALTHY_STEP_PREFIX = f"mcp__{_HEALTHY_NAME.replace('-', '_')}__"


@dataclass(frozen=True)
class _Turn:
    chat_id: str
    steps: list[str]
    reply: str
    seconds: float
    log_offset: int  # the private backend's log size just before the page opened
    log: str  # what it logged from there until the reply completed


def _stdio_config(name: str, script: Path, *args: str, connect_timeout: float | None = None) -> dict[str, object]:
    config: dict[str, object] = {
        "name": name,
        "type": "stdio",
        "command": sys.executable,
        "args": [str(script), *args],
        "description": f"Lane-C probe server {name}",
        "enabled": True,
    }
    if connect_timeout is not None:
        config["connectTimeout"] = connect_timeout
    return config


def _persist_mcp_servers(api_url: str, configs: list[dict[str, object]]) -> None:
    http_json(
        "PUT",
        f"{api_url}/api/v1/config/mcpServers",
        body={"value": {"mcpConfigs": configs}, "deviceId": "e2e-hung-mcp"},
    )
    record = http_json("GET", f"{api_url}/api/v1/config/mcpServers")
    value = record.get("value") if isinstance(record, dict) else None
    stored = value.get("mcpConfigs") if isinstance(value, dict) else None
    names = [c.get("name") for c in stored if isinstance(c, dict)] if isinstance(stored, list) else None
    assert names == [c["name"] for c in configs], f"backend mcpServers is {record!r}"


def _create_agent(api_url: str, suffix: str, ledger: E2EResourceLedger) -> str:
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        body={
            "name": f"Hung MCP Lane-C E2E {suffix}",
            "description": "Lane-C probe: a hung MCP server must not hold back the chats of its agent",
            "system_prompt": "You are a helpful personal assistant.",
            "skill_ids": [],
            "mcp_ids": [_HEALTHY_NAME, _HUNG_NAME],
            "enabled_builtin_tools": [],
        },
    )
    assert isinstance(created, dict), created
    data = created.get("data")
    agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    ledger.register("agent", agent_id)

    bound = http_json("GET", f"{api_url}/api/v1/user-agents/{agent_id}")
    bound_data = bound.get("data") if isinstance(bound, dict) else None
    bound_ids = bound_data.get("mcp_ids") if isinstance(bound_data, dict) else None
    assert isinstance(bound_ids, list) and {_HEALTHY_NAME, _HUNG_NAME} <= set(bound_ids), bound
    return agent_id


def _healthy_steps(chat_id: str, api_url: str) -> list[str]:
    """Successful tool steps of the healthy server recorded on a *completed* assistant turn."""
    steps: list[str] = []
    for message in stored_messages(chat_id, api_url):
        metadata = message.get("metadata")
        if message.get("role") != "assistant" or not isinstance(metadata, dict):
            continue
        if metadata.get("completionStatus") != "complete":
            continue
        recorded = metadata.get("progressSteps")
        for step in recorded if isinstance(recorded, list) else []:
            key = step.get("step_key") if isinstance(step, dict) else None
            if isinstance(key, str) and key.startswith(_HEALTHY_STEP_PREFIX) and not key.endswith("_error"):
                steps.append(key)
    return steps


def _stored_digest(chat_id: str, api_url: str) -> str:
    """One line per message: its role and the tool steps it recorded, for a failed wait."""
    lines: list[str] = []
    for message in stored_messages(chat_id, api_url):
        metadata = message.get("metadata")
        recorded = metadata.get("progressSteps") if isinstance(metadata, dict) else None
        keys = [s.get("step_key") for s in recorded if isinstance(s, dict)] if isinstance(recorded, list) else []
        lines.append(f"{message.get('role')}: {keys}")
    return "\n".join(lines)


def _poll[T](read: Callable[[], T | None], *, timeout_sec: float, failure: Callable[[], str]) -> T:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        found = read()
        if found:
            return found
        time.sleep(2.0)
    raise AssertionError(failure())


def _backend_log_since(offset: int, api_url: str) -> str:
    path = backend_log_path(api_url=api_url)
    assert path.is_file(), f"no backend log at {path}"
    with path.open("rb") as handle:
        handle.seek(offset)
        return handle.read().decode("utf-8", errors="replace")


def _log_with(marker: str, offset: int, api_url: str, *, timeout_sec: float) -> str:
    """The backend log from *offset* on, as soon as it carries *marker*."""

    def read() -> str | None:
        log = _backend_log_since(offset, api_url)
        return log if marker in log else None

    return _poll(read, timeout_sec=timeout_sec, failure=lambda: f"the backend never logged {marker!r} after offset {offset}")


def _spawned_pids(spawn_log: Path) -> list[int]:
    return [int(token) for token in spawn_log.read_text(encoding="utf-8").split()] if spawn_log.is_file() else []


def _alive(pids: list[int]) -> list[int]:
    alive: list[int] = []
    for pid in pids:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        alive.append(pid)
    return alive


def _settle_to_one_start(spawn_log: Path, *, timeout_sec: float) -> list[int]:
    """The hung server's processes alive once at most one is left (the previous start is still being torn down)."""
    deadline = time.monotonic() + timeout_sec
    while True:
        alive = _alive(_spawned_pids(spawn_log))
        if len(alive) <= 1 or time.monotonic() >= deadline:
            return alive
        time.sleep(1.0)


def _ask_for_ping(ui_url: str, api_url: str, tmp_path: Path, ledger: E2EResourceLedger, agent_id: str, chat_id: str) -> _Turn:
    """A new chat of the agent: the user asks for the healthy server's tool and the turn must complete."""
    created = http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        body={
            "chat_id": chat_id,
            "title": "Hung MCP Lane-C E2E",
            "agent_id": agent_id,
            "action_mode": "agent",
            "messages": [],
        },
    )
    assert isinstance(created, dict) and created.get("success") is True, created
    ledger.register("chat", chat_id)

    offset = snapshot_backend_log_offset(api_url)
    probe = SkillChat(skill_name=_PROBE_SKILL_ID, agent_id=agent_id, chat_id=chat_id, out=tmp_path, log_offset=offset)
    chat_url = f"{ui_url.rstrip('/')}{probe.ui_path}"

    def agent_bound(client: ChromeMcpClient, page: McpPage) -> None:
        applied = wait_for_state(
            client, page, f"({_AGENT_BOUND_JS})({json.dumps(agent_id)})", timeout_sec=90.0, page_url=chat_url
        )
        assert applied.get("ready") is True, applied

    started = time.monotonic()
    drive_chat_turn(ui_url, probe, _PROMPT, invoke_skill=False, before_send=agent_bound)
    steps = _poll(
        lambda: _healthy_steps(chat_id, api_url),
        timeout_sec=300.0,
        failure=lambda: f"no successful {_HEALTHY_NAME!r} tool step; stored messages: {_stored_digest(chat_id, api_url)}",
    )
    reply = _poll(
        lambda: (completed_assistant_replies(stored_messages(chat_id, api_url)) or [None])[-1],
        timeout_sec=120.0,
        failure=lambda: f"no completed assistant reply; stored messages: {_stored_digest(chat_id, api_url)}",
    )
    return _Turn(chat_id, steps, reply, time.monotonic() - started, offset, _backend_log_since(offset, api_url))


def _report(label: str, turn: _Turn) -> None:
    """Print the turn and the log lines about the hung server, so a PASS carries what the backend actually did."""
    print(f"E2E_HUNG_MCP_TURN[{label}]: chat={turn.chat_id} seconds={turn.seconds:.1f} steps={turn.steps}", flush=True)
    print(f"E2E_HUNG_MCP_REPLY[{label}]: {turn.reply[:300]!r}", flush=True)
    for line in turn.log.splitlines():
        if _HUNG_NAME in line or "MCPStartupProbe" in line:
            print(f"E2E_HUNG_MCP_LOG[{label}]: {line[:400]}", flush=True)


def _assert_served_by_healthy_server(turn: _Turn) -> None:
    assert turn.steps, turn
    # The prompt never contains "pong": a match can only come from the tool's result relayed by the model.
    assert "pong" in turn.reply.lower(), f"the reply does not carry the tool's result: {turn.reply!r}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_hung_mcp_server_start_does_not_hold_back_the_next_chat(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider not ready — run ./myrm-dev ready --chrome")

    suffix = uuid.uuid4().hex[:8]
    hung_script = tmp_path / f"hung_probe_{suffix}.py"
    hung_script.write_text(_HUNG_STUB_SOURCE, encoding="utf-8")
    spawn_log = tmp_path / "hung_spawns.txt"
    _persist_mcp_servers(
        api_url,
        [
            _stdio_config(_HEALTHY_NAME, _HEALTHY_STUB),
            _stdio_config(_HUNG_NAME, hung_script, str(spawn_log), connect_timeout=_HUNG_CONNECT_TIMEOUT_SEC),
        ],
    )
    agent_id = _create_agent(api_url, suffix, e2e_resource_ledger)

    first = _ask_for_ping(ui_url, api_url, tmp_path, e2e_resource_ledger, agent_id, f"e2ehung1{suffix}")
    _report("1", first)
    _assert_served_by_healthy_server(first)
    spawned_for_first = _spawned_pids(spawn_log)
    assert spawned_for_first, "the first chat never started the hung server, so there is nothing to defer"
    assert _START_GIVEN_UP in first.log, f"the first build did not give the hung server up:\n{first.log[-3000:]}"

    second = _ask_for_ping(ui_url, api_url, tmp_path, e2e_resource_ledger, agent_id, f"e2ehung2{suffix}")
    _report("2", second)
    _assert_served_by_healthy_server(second)
    assert _REFUSED_AT_ONCE.search(second.log), (
        f"the second build did not refuse the hung server from the pool's state:\n{second.log[-3000:]}"
    )

    # The retry the build handed off runs on its own: the hung server never answers, so it ends in a failure the pool
    # logs there, and it has started the server again, which the server's own record of its starts confirms.
    probe_log = _log_with(_PROBE_SETTLED, second.log_offset, api_url, timeout_sec=60.0)
    for line in probe_log.splitlines():
        if _PROBE_SETTLED in line:
            print(f"E2E_HUNG_MCP_PROBE: {line[:400]}", flush=True)
    spawned = _spawned_pids(spawn_log)
    assert len(spawned) > len(spawned_for_first), "the background probe never started the hung server again"

    # One start of the hung server at a time: more would be starts that nobody released.
    alive = _settle_to_one_start(spawn_log, timeout_sec=30.0)
    print(f"E2E_HUNG_MCP_SPAWNS: for_first_chat={len(spawned_for_first)} total={len(spawned)} alive={alive}", flush=True)
    assert len(alive) <= 1, f"hung server processes piled up: {alive}"
