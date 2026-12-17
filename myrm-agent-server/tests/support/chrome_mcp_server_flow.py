"""Chrome LIVE E2E support: real chat turns of an agent bound to stdio MCP servers whose start misbehaves.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: private SHPOIB backend + CDP page helpers)
- tests.support.chrome_skill_hooks_composer::drive_chat_turn (POS: the chat page's composer, driven through the browser)
- tests.support.chrome_skill_hooks_live_e2e::SkillChat (POS: one probe: agent, chat, the folder a turn writes into)
- tests.support.chrome_skill_hooks_observe (POS: what a turn left behind in the stored messages)
- tests.support.e2e_runtime_guard::E2EResourceLedger (POS: resources the runtime seal destroys)
- cdp_chat.support (POS: the private backend's log)

[OUTPUT]
- prepare_live_runtime: the runtime's UI session and live model providers, ready for a real turn
- stdio_config / persist_mcp_servers / create_agent: stdio servers saved through the product's config API, and an agent bound to them
- HEALTHY_NAME / HEALTHY_STUB / HUNG_STUB_SOURCE: the healthy stdio server every probe agent carries, and the source of a server that starts and never answers
- prepare_agent_with_hung_server: both servers saved and bound to a new agent, and the file where the hung one records its starts
- ping_prompt / tool_step_prefix / assert_tool_result_relayed / give_up_marker / refused_at_once: the prompt that makes the model call a server's ping tool, and how the recorded steps, the reply and the backend log show that it did
- Turn / ask_in_new_chat: a new chat of the agent in which the user sends a prompt through the page, with the tool steps it recorded, its reply and what the backend logged meanwhile; optional hooks run with the page open before and after the send
- report: print a turn and the log lines about the given servers
- log_offset / log_with / backend_log_since / spawned_pids / alive_pids / settle_to_one_start / poll: wait for and read the backend log and a stub's spawn record

[POS]
Shared by the Chrome LIVE E2E files that run a real agent turn against MCP stubs that hang or recover at startup. The
turns, the saved servers and the chats live in the ephemeral PRIVATE namespace, so the runtime seal destroys them.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import (  # noqa: E402
    backend_log_path,
    snapshot_backend_log_offset,
    wait_e2e_provider_ready,
)

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    ChromeMcpClient,
    McpPage,
    http_json,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_skill_hooks_composer import drive_chat_turn  # noqa: E402
from tests.support.chrome_skill_hooks_live_e2e import SkillChat  # noqa: E402
from tests.support.chrome_skill_hooks_observe import completed_assistant_replies, stored_messages  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger  # noqa: E402

# Any skill id works: the chat page needs one to open, and the turn never invokes it.
_PROBE_SKILL_ID = "content-distribution-pipeline"

_AGENT_BOUND_JS = """((agentId) => {
  const bound = window.__myrmChatStore?.getState?.()?.agentConfig?.agentId ?? null;
  return { ready: bound === agentId, bound };
})"""

_DEVICE_ID = "e2e-mcp-server-flow"

# What a test does with the open chat page: it gets the browser client and the page.
PageHook = Callable[[ChromeMcpClient, McpPage], None]

HEALTHY_NAME = "e2e-minimal"
HEALTHY_STUB = Path(__file__).resolve().parent / "e2e_minimal_stdio_mcp_server.py"

# Records its pid for the test, then never speaks MCP. It leaves with the backend that spawned it, or after a bound of
# its own, so an aborted run leaves nothing behind.
HUNG_STUB_SOURCE = """\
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


@dataclass(frozen=True)
class Turn:
    chat_id: str
    steps: list[str]
    reply: str
    seconds: float
    log_offset: int  # the private backend's log size just before the page opened
    log: str  # what it logged from there until the reply completed


def ping_prompt(server_name: str) -> str:
    """The prompt that makes the model call *server_name*'s ping tool and relay what it returned."""
    return (
        f"请调用 {server_name} MCP server 提供的 ping 工具。这是一个真实存在的 MCP 工具，"
        "必须真正调用它，禁止自己编造或用代码模拟。然后把工具返回的原始结果一字不差地告诉我，"
        "最后回复 OK。"
    )


def tool_step_prefix(server_name: str) -> str:
    """MCP tools are recorded as ``mcp__{server}__{tool}``, the server component sanitized to underscores."""
    return f"mcp__{server_name.replace('-', '_')}__"


def assert_tool_result_relayed(turn: Turn) -> None:
    """The turn called a tool and the model relayed its result."""
    assert turn.steps, turn
    # The prompts never contain "pong": a match can only come from the tool's result relayed by the model.
    assert "pong" in turn.reply.lower(), f"the reply does not carry the tool's result: {turn.reply!r}"


def give_up_marker(server_name: str) -> str:
    """The warning a build logs for a server it gave up on."""
    return f"MCP server '{server_name}' failed to connect, skipping:"


def refused_at_once(server_name: str) -> re.Pattern[str]:
    """The two shapes of "refused at once": the pool's deferral to a background probe, and its cooldown after a failure."""
    return re.compile(
        rf"{re.escape(give_up_marker(server_name))} "
        r"MCP connection \w+ (?:is retried in the background after a slow failed start|in startup backoff cooldown)"
    )


def prepare_live_runtime(api_url: str) -> None:
    """The runtime's UI session and live model providers, ready for a real turn."""
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider not ready — run ./myrm-dev ready --chrome")


def stdio_config(name: str, script: Path, *args: str, connect_timeout: float | None = None) -> dict[str, object]:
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


def persist_mcp_servers(api_url: str, configs: list[dict[str, object]]) -> None:
    http_json(
        "PUT",
        f"{api_url}/api/v1/config/mcpServers",
        body={"value": {"mcpConfigs": configs}, "deviceId": _DEVICE_ID},
    )
    record = http_json("GET", f"{api_url}/api/v1/config/mcpServers")
    value = record.get("value") if isinstance(record, dict) else None
    stored = value.get("mcpConfigs") if isinstance(value, dict) else None
    names = [c.get("name") for c in stored if isinstance(c, dict)] if isinstance(stored, list) else None
    assert names == [c["name"] for c in configs], f"backend mcpServers is {record!r}"


def create_agent(api_url: str, suffix: str, ledger: E2EResourceLedger, server_names: list[str]) -> str:
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        body={
            "name": f"MCP start Lane-C E2E {suffix}",
            "description": "Lane-C probe: an MCP server that starts badly must not hold back the chats of its agent",
            "system_prompt": "You are a helpful personal assistant.",
            "skill_ids": [],
            "mcp_ids": server_names,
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
    assert isinstance(bound_ids, list) and set(server_names) <= set(bound_ids), bound
    return agent_id


def successful_steps(chat_id: str, api_url: str, step_prefix: str) -> list[str]:
    """Successful tool steps under *step_prefix* recorded on a *completed* assistant turn.

    MCP tools are named ``mcp__{server}__{tool}`` with the server component sanitized to underscores, and a failed
    call's step key ends in ``_error``.
    """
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
            if isinstance(key, str) and key.startswith(step_prefix) and not key.endswith("_error"):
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


def poll[T](read: Callable[[], T | None], *, timeout_sec: float, failure: Callable[[], str], interval_sec: float = 2.0) -> T:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        found = read()
        if found:
            return found
        time.sleep(interval_sec)
    raise AssertionError(failure())


def log_offset(api_url: str) -> int:
    """The private backend's log size now: reading from it later sees only what was logged since."""
    return snapshot_backend_log_offset(api_url)


def backend_log_since(offset: int, api_url: str) -> str:
    path = backend_log_path(api_url=api_url)
    assert path.is_file(), f"no backend log at {path}"
    with path.open("rb") as handle:
        handle.seek(offset)
        return handle.read().decode("utf-8", errors="replace")


def log_with(marker: str, offset: int, api_url: str, *, timeout_sec: float) -> str:
    """The backend log from *offset* on, as soon as it carries *marker*."""

    def read() -> str | None:
        log = backend_log_since(offset, api_url)
        return log if marker in log else None

    return poll(read, timeout_sec=timeout_sec, failure=lambda: f"the backend never logged {marker!r} after offset {offset}")


def prepare_agent_with_hung_server(
    api_url: str, tmp_path: Path, ledger: E2EResourceLedger, *, suffix: str, hung_name: str, connect_timeout: float
) -> tuple[str, Path]:
    """The healthy server and one that starts and never answers, saved and bound to a new agent.

    Returns the agent's id and the file where the hung server records one pid per start.
    """
    script = tmp_path / f"hung_probe_{suffix}.py"
    script.write_text(HUNG_STUB_SOURCE, encoding="utf-8")
    spawn_log = tmp_path / "hung_spawns.txt"
    persist_mcp_servers(
        api_url,
        [
            stdio_config(HEALTHY_NAME, HEALTHY_STUB),
            stdio_config(hung_name, script, str(spawn_log), connect_timeout=connect_timeout),
        ],
    )
    return create_agent(api_url, suffix, ledger, [HEALTHY_NAME, hung_name]), spawn_log


def spawned_pids(spawn_log: Path) -> list[int]:
    """The pids a stub recorded, one per start."""
    return [int(token) for token in spawn_log.read_text(encoding="utf-8").split()] if spawn_log.is_file() else []


def alive_pids(spawn_log: Path) -> list[int]:
    """The processes a stub started that are still running."""
    alive: list[int] = []
    for pid in spawned_pids(spawn_log):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        alive.append(pid)
    return alive


def settle_to_one_start(spawn_log: Path, *, timeout_sec: float) -> list[int]:
    """The stub's processes alive once at most one is left (the previous start is still being torn down)."""
    deadline = time.monotonic() + timeout_sec
    while True:
        alive = alive_pids(spawn_log)
        if len(alive) <= 1 or time.monotonic() >= deadline:
            return alive
        time.sleep(1.0)


def ask_in_new_chat(
    ui_url: str,
    api_url: str,
    tmp_path: Path,
    ledger: E2EResourceLedger,
    agent_id: str,
    chat_id: str,
    *,
    prompt: str,
    step_prefix: str,
    composing: PageHook | None = None,
    after_send: PageHook | None = None,
) -> Turn:
    """A new chat of the agent: the user sends *prompt* and a tool of *step_prefix* must serve a completed turn.

    *composing* runs with the page open once the chat runs on the agent, before the prompt is typed; *after_send* runs
    right after the prompt was sent, the page still open.
    """
    created = http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        body={
            "chat_id": chat_id,
            "title": "MCP start Lane-C E2E",
            "agent_id": agent_id,
            "action_mode": "agent",
            "messages": [],
        },
    )
    assert isinstance(created, dict) and created.get("success") is True, created
    ledger.register("chat", chat_id)

    offset = log_offset(api_url)
    probe = SkillChat(skill_name=_PROBE_SKILL_ID, agent_id=agent_id, chat_id=chat_id, out=tmp_path, log_offset=offset)
    chat_url = f"{ui_url.rstrip('/')}{probe.ui_path}"

    def before_send(client: ChromeMcpClient, page: McpPage) -> None:
        applied = wait_for_state(
            client, page, f"({_AGENT_BOUND_JS})({json.dumps(agent_id)})", timeout_sec=90.0, page_url=chat_url
        )
        assert applied.get("ready") is True, applied
        if composing is not None:
            composing(client, page)

    started = time.monotonic()
    drive_chat_turn(ui_url, probe, prompt, invoke_skill=False, before_send=before_send, while_open=after_send)
    steps = poll(
        lambda: successful_steps(chat_id, api_url, step_prefix),
        timeout_sec=300.0,
        failure=lambda: f"no successful {step_prefix!r} tool step; stored messages: {_stored_digest(chat_id, api_url)}",
    )
    reply = poll(
        lambda: (completed_assistant_replies(stored_messages(chat_id, api_url)) or [None])[-1],
        timeout_sec=120.0,
        failure=lambda: f"no completed assistant reply; stored messages: {_stored_digest(chat_id, api_url)}",
    )
    return Turn(chat_id, steps, reply, time.monotonic() - started, offset, backend_log_since(offset, api_url))


def report(label: str, turn: Turn, servers: tuple[str, ...]) -> None:
    """Print the turn and the log lines about *servers*, so a PASS carries what the backend actually did."""
    print(f"E2E_MCP_TURN[{label}]: chat={turn.chat_id} seconds={turn.seconds:.1f} steps={turn.steps}", flush=True)
    print(f"E2E_MCP_REPLY[{label}]: {turn.reply[:300]!r}", flush=True)
    for line in turn.log.splitlines():
        if "MCPStartupProbe" in line or any(server in line for server in servers):
            print(f"E2E_MCP_LOG[{label}]: {line[:400]}", flush=True)
