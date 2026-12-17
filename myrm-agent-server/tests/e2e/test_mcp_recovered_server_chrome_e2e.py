"""Chrome LIVE Lane-C E2E: an MCP server that hung at startup and then recovers serves the chats after its probe.

An agent is bound to a healthy stdio MCP server and to a flaky one whose first starts hang (they never answer
``initialize``) and whose later starts are a working server. Three real chats, each its own agent build:

1. The first chat meets the hung starts: the build gives the flaky server up and the healthy tool serves the turn.
2. The second chat is refused the flaky server at once while a background probe starts it again; that start works.
3. The third chat asks the model for the flaky server's own tool: the pool hands it the connection the probe warmed, so
   the tool answers and no start happens for this chat.

The tool calls and the closing words come from the real model. The refusal is read from the private backend's log,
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
    HEALTHY_STUB,
    Turn,
    ask_in_new_chat,
    assert_tool_result_relayed,
    create_agent,
    give_up_marker,
    persist_mcp_servers,
    ping_prompt,
    poll,
    prepare_live_runtime,
    refused_at_once,
    report,
    settle_to_one_start,
    spawned_pids,
    stdio_config,
    tool_step_prefix,
)
from tests.support.e2e_runtime_guard import E2EResourceLedger

_FLAKY_NAME = "e2e-flaky"

# One attempt of a hung start lasts this long and the pool makes three; the first build waits through the pool's whole
# start budget (24 s as measured), well inside the 45 s of silence the chat page tolerates before it treats a stream
# as dead. A later start has to be a working server within this limit too.
_CONNECT_TIMEOUT_SEC = 6.0

# The first build makes three starts, so the probe's first start is the first that works; had the first build made
# fewer, the probe's second attempt would be.
_HUNG_STARTS = 3

# Records its pid for the test. The first starts then never speak MCP and leave with the backend that spawned them, or
# after a bound of their own; a later start becomes the minimal working server in the same process.
_FLAKY_STUB_SOURCE = """\
import os
import sys
import time

with open(sys.argv[1], "a", encoding="utf-8") as spawned:
    spawned.write(f"{os.getpid()}\\n")
with open(sys.argv[1], encoding="utf-8") as spawned:
    start_number = len(spawned.read().split())
if start_number > int(sys.argv[3]):
    os.execv(sys.executable, [sys.executable, sys.argv[2]])
parent = os.getppid()
deadline = time.monotonic() + 900
while os.getppid() == parent and time.monotonic() < deadline:
    time.sleep(0.5)
"""


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_mcp_server_that_recovers_serves_the_chat_after_its_background_probe(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_live_runtime(api_url)

    suffix = uuid.uuid4().hex[:8]
    flaky_script = tmp_path / f"flaky_probe_{suffix}.py"
    flaky_script.write_text(_FLAKY_STUB_SOURCE, encoding="utf-8")
    spawn_log = tmp_path / "flaky_spawns.txt"
    persist_mcp_servers(
        api_url,
        [
            stdio_config(HEALTHY_NAME, HEALTHY_STUB),
            stdio_config(
                _FLAKY_NAME,
                flaky_script,
                str(spawn_log),
                str(HEALTHY_STUB),
                str(_HUNG_STARTS),
                connect_timeout=_CONNECT_TIMEOUT_SEC,
            ),
        ],
    )
    agent_id = create_agent(api_url, suffix, e2e_resource_ledger, [HEALTHY_NAME, _FLAKY_NAME])

    def ask(chat_id: str, server_name: str) -> Turn:
        return ask_in_new_chat(
            ui_url,
            api_url,
            tmp_path,
            e2e_resource_ledger,
            agent_id,
            chat_id,
            prompt=ping_prompt(server_name),
            step_prefix=tool_step_prefix(server_name),
        )

    first = ask(f"e2erec1{suffix}", HEALTHY_NAME)
    report("1", first, (_FLAKY_NAME,))
    assert_tool_result_relayed(first)
    assert spawned_pids(spawn_log), "the first chat never started the flaky server, so there is nothing to recover"
    assert give_up_marker(_FLAKY_NAME) in first.log, f"the first build did not give the flaky server up:\n{first.log[-3000:]}"

    second = ask(f"e2erec2{suffix}", HEALTHY_NAME)
    report("2", second, (_FLAKY_NAME,))
    assert_tool_result_relayed(second)
    assert refused_at_once(_FLAKY_NAME).search(second.log), (
        f"the second build did not refuse the flaky server from the pool's state:\n{second.log[-3000:]}"
    )

    # The probe the second build handed off starts the server again, and the first start past the hung ones works.
    spawned_by_probe = poll(
        lambda: spawned_pids(spawn_log) if len(spawned_pids(spawn_log)) > _HUNG_STARTS else None,
        timeout_sec=90.0,
        failure=lambda: f"the background probe never made a start past the hung ones: {spawned_pids(spawn_log)}",
    )

    third = ask(f"e2erec3{suffix}", _FLAKY_NAME)
    report("3", third, (_FLAKY_NAME,))
    assert_tool_result_relayed(third)
    assert give_up_marker(_FLAKY_NAME) not in third.log, f"the third build still gave the flaky server up:\n{third.log[-3000:]}"
    assert spawned_pids(spawn_log) == spawned_by_probe, "the third chat started the flaky server instead of finding it warm"

    # The probe's working start stays pooled; every hung start was released.
    alive = settle_to_one_start(spawn_log, timeout_sec=30.0)
    print(f"E2E_MCP_SPAWNS: total={len(spawned_by_probe)} alive={alive} serving={spawned_by_probe[-1]}", flush=True)
    assert alive == [spawned_by_probe[-1]], f"processes besides the one serving are alive: {alive}"
