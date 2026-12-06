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

import uuid
from pathlib import Path

import pytest

from tests.support.chrome_mcp_e2e import get_e2e_api_url, get_e2e_ui_url
from tests.support.chrome_mcp_server_flow import (
    HEALTHY_NAME,
    Turn,
    ask_in_new_chat,
    assert_tool_result_relayed,
    give_up_marker,
    log_with,
    ping_prompt,
    prepare_agent_with_hung_server,
    prepare_live_runtime,
    refused_at_once,
    report,
    settle_to_one_start,
    spawned_pids,
    tool_step_prefix,
)
from tests.support.e2e_runtime_guard import E2EResourceLedger

_HUNG_NAME = "e2e-hung"

# One attempt of the hung start lasts this long and the pool makes three. The first build waits through the pool's whole
# start budget for the server (24 s as measured), well inside the 45 s of silence the chat page tolerates before it
# treats a stream as dead.
_HUNG_CONNECT_TIMEOUT_SEC = 6.0

# The private backend's log does not carry the info line that announces the probe's retry; the warning the probe logs
# when that retry fails is there, and the hung server never answers.
_PROBE_SETTLED = "[MCPStartupProbe] Background start of"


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
    prepare_live_runtime(api_url)

    suffix = uuid.uuid4().hex[:8]
    agent_id, spawn_log = prepare_agent_with_hung_server(
        api_url,
        tmp_path,
        e2e_resource_ledger,
        suffix=suffix,
        hung_name=_HUNG_NAME,
        connect_timeout=_HUNG_CONNECT_TIMEOUT_SEC,
    )

    def ask_for_ping(chat_id: str) -> Turn:
        return ask_in_new_chat(
            ui_url,
            api_url,
            tmp_path,
            e2e_resource_ledger,
            agent_id,
            chat_id,
            prompt=ping_prompt(HEALTHY_NAME),
            step_prefix=tool_step_prefix(HEALTHY_NAME),
        )

    first = ask_for_ping(f"e2ehung1{suffix}")
    report("1", first, (_HUNG_NAME,))
    assert_tool_result_relayed(first)
    spawned_for_first = spawned_pids(spawn_log)
    assert spawned_for_first, "the first chat never started the hung server, so there is nothing to defer"
    assert give_up_marker(_HUNG_NAME) in first.log, f"the first build did not give the hung server up:\n{first.log[-3000:]}"

    second = ask_for_ping(f"e2ehung2{suffix}")
    report("2", second, (_HUNG_NAME,))
    assert_tool_result_relayed(second)
    assert refused_at_once(_HUNG_NAME).search(second.log), (
        f"the second build did not refuse the hung server from the pool's state:\n{second.log[-3000:]}"
    )

    # The retry the build handed off runs on its own: the hung server never answers, so it ends in a failure the pool
    # logs there, and it has started the server again, which the server's own record of its starts confirms.
    probe_log = log_with(_PROBE_SETTLED, second.log_offset, api_url, timeout_sec=60.0)
    for line in probe_log.splitlines():
        if _PROBE_SETTLED in line:
            print(f"E2E_MCP_PROBE: {line[:400]}", flush=True)
    spawned = spawned_pids(spawn_log)
    assert len(spawned) > len(spawned_for_first), "the background probe never started the hung server again"

    # One start of the hung server at a time: more would be starts that nobody released.
    alive = settle_to_one_start(spawn_log, timeout_sec=30.0)
    print(f"E2E_MCP_SPAWNS: for_first_chat={len(spawned_for_first)} total={len(spawned)} alive={alive}", flush=True)
    assert len(alive) <= 1, f"hung server processes piled up: {alive}"
