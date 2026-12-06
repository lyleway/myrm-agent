"""Chrome LIVE Lane-C E2E: leaving the composer cancels a turn warm-up that is stuck in a hung MCP start.

The chat page warms a turn up when it opens a chat and when the composer gains focus (the server builds the agent and
starts its MCP servers), and cancels the warm-up a moment after focus leaves the composer. An agent is bound to a healthy
stdio MCP server and to one whose process starts and never answers ``initialize`` (an ``npx`` server stuck on the network
behaves this way).

``test_leaving_the_composer_releases_the_hung_start`` follows one user through three steps:

1. The chat opens and its warm-up is stuck in the hung start; focus leaves the composer. The page's cancel request is
   answered, the hung process is stopped within seconds, and the pool makes no further attempt: a start nobody released
   would begin its next attempt inside the quiet window. A cancelled start is no failure either: nothing is logged as
   given up.
2. The composer gains focus again: the pool starts the server at once, where a recorded slow failure would have it refuse
   it, and leaving the composer once more stops that start the same way.
3. The user types and sends: the healthy tool serves the turn and the hung server is given up as it always is.

The tool call and the closing words come from the real model. The refusal and the give-up are read from the private
backend's log, because the pool's own branches write them and no other path does. The PRIVATE namespace is ephemeral, so
the saved config, agent and chats are destroyed with the runtime at seal time.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.support.chrome_composer_prewarm import focus_composer, leave_composer, prewarm_requests
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url
from tests.support.chrome_mcp_server_flow import (
    HEALTHY_NAME,
    alive_pids,
    ask_in_new_chat,
    assert_tool_result_relayed,
    backend_log_since,
    give_up_marker,
    log_offset,
    ping_prompt,
    poll,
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

# One attempt of a hung start lasts this long and the pool makes three, so a build nobody cancels gives the server up
# after about 24 s, well inside the 45 s of silence the chat page tolerates before it treats a stream as dead.
_HUNG_CONNECT_TIMEOUT_SEC = 6.0

_REQUEST_TIMEOUT_SEC = 20.0
_HUNG_PROCESS_TIMEOUT_SEC = 60.0
# A cancelled start ends in seconds: its process is stopped, which the SDK's own teardown makes wait up to 2 s.
_RELEASE_BUDGET_SEC = 15.0
# Longer than one attempt, the SDK stopping its process and the pool's retry delay together (about 8.3 s): a start nobody
# released would have begun its next attempt by then.
_QUIET_SEC = 9.0


class _Timeline:
    """What the test did and what the hung server's processes did, each with the seconds since the timeline began."""

    def __init__(self, spawn_log: Path) -> None:
        self._began = time.monotonic()
        self._spawn_log = spawn_log
        self._events: list[str] = []
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._watcher = threading.Thread(target=self._watch, daemon=True)
        self._watcher.start()

    def mark(self, event: str) -> None:
        with self._lock:
            self._events.append(f"+{time.monotonic() - self._began:.1f}s {event}")

    def _watch(self) -> None:
        running: set[int] = set()
        known: set[int] = set()
        while not self._done.wait(0.1):
            for pid in spawned_pids(self._spawn_log):
                if pid not in known:
                    known.add(pid)
                    running.add(pid)
                    self.mark(f"spawn {pid}")
            for pid in sorted(running - set(alive_pids(self._spawn_log))):
                running.discard(pid)
                self.mark(f"exit {pid}")

    def render(self) -> str:
        with self._lock:
            return " | ".join(self._events)

    def stop(self) -> str:
        self._done.set()
        self._watcher.join()
        return self.render()


def _answered(requests: list[str], method: str) -> int:
    """How many of the page's warm-up requests with *method* the server has answered."""
    return sum(1 for request in requests if request.startswith(f"{method} ") and "answered@never" not in request)


def _log_excerpt(offset: int, api_url: str) -> str:
    """The backend's lines about the warm-up and the MCP servers since *offset*."""
    lines = [
        line[:260]
        for line in backend_log_since(offset, api_url).splitlines()
        if "prewarm" in line.lower() or "MCP" in line or _HUNG_NAME in line
    ]
    return "\n".join(lines[-40:])


def _describer(client: ChromeMcpClient, page: McpPage, timeline: _Timeline, offset: int, api_url: str) -> Callable[[], str]:
    """What the test did, what the page asked of the server and what the backend logged, for a failure message."""

    def describe() -> str:
        return (
            f"timeline: {timeline.render()}\npage requests: {prewarm_requests(client, page)}\n"
            f"backend log:\n{_log_excerpt(offset, api_url)}"
        )

    return describe


def _leave_and_wait_for_release(
    client: ChromeMcpClient, page: McpPage, spawn_log: Path, timeline: _Timeline, describe: Callable[[], str], *, label: str
) -> list[int]:
    """Focus leaves the composer while a hung process runs; waits until the page's cancel is answered and that process is gone.

    Returns the pids of the starts recorded by then; *describe* says what the page and the backend did, for a failure.
    """
    running_at_leave = alive_pids(spawn_log)
    assert running_at_leave, f"{label}: no hung process was running when focus left the composer\n{describe()}"
    cancels_before = _answered(prewarm_requests(client, page), "DELETE")
    native_leave = leave_composer(client, page)
    timeline.mark(f"{label}: focus left (raised by the browser: {native_leave})")
    poll(
        lambda: True if _answered(prewarm_requests(client, page), "DELETE") > cancels_before else None,
        timeout_sec=_REQUEST_TIMEOUT_SEC,
        interval_sec=0.1,
        failure=lambda: f"{label}: the page's cancel request was not answered\n{describe()}",
    )
    timeline.mark(f"{label}: cancel answered")
    poll(
        lambda: True if not set(alive_pids(spawn_log)) & set(running_at_leave) else None,
        timeout_sec=_RELEASE_BUDGET_SEC,
        interval_sec=0.1,
        failure=lambda: f"{label}: the hung start was not released\n{describe()}",
    )
    return spawned_pids(spawn_log)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_leaving_the_composer_releases_the_hung_start(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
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
    offset = log_offset(api_url)
    timeline = _Timeline(spawn_log)

    def leave_twice(client: ChromeMcpClient, page: McpPage) -> None:
        describe = _describer(client, page, timeline, offset, api_url)

        def assert_quiet_and_clean(released_with: list[int], *, label: str) -> None:
            time.sleep(_QUIET_SEC)
            timeline.mark(f"{label}: quiet window over")
            assert spawned_pids(spawn_log) == released_with, f"{label}: the pool went on trying the hung server\n{describe()}"
            log = backend_log_since(offset, api_url)
            assert give_up_marker(_HUNG_NAME) not in log, f"{label}: the cancelled start was logged as a failure\n{describe()}"
            assert not refused_at_once(_HUNG_NAME).search(log), f"{label}: the pool refused the server\n{describe()}"

        prewarm_requests(client, page)  # starts the recorder before the requests it should see
        poll(
            lambda: alive_pids(spawn_log) or None,
            timeout_sec=_HUNG_PROCESS_TIMEOUT_SEC,
            interval_sec=0.2,
            failure=lambda: f"the chat's own warm-up never started the hung server\n{describe()}",
        )
        released_with = _leave_and_wait_for_release(client, page, spawn_log, timeline, describe, label="opening warm-up")
        assert_quiet_and_clean(released_with, label="opening warm-up")

        # The server answered the cancel before this focus asked for a warm-up, so nothing of the old one is left to
        # start it again.
        warm_ups_before = _answered(prewarm_requests(client, page), "POST")
        native_focus = focus_composer(client, page)
        timeline.mark(f"focus warm-up: focus gained (raised by the browser: {native_focus})")
        poll(
            lambda: True if _answered(prewarm_requests(client, page), "POST") > warm_ups_before else None,
            timeout_sec=_REQUEST_TIMEOUT_SEC,
            interval_sec=0.1,
            failure=lambda: f"focus warm-up: the warm-up request was not answered\n{describe()}",
        )
        poll(
            lambda: alive_pids(spawn_log) or None,
            timeout_sec=_HUNG_PROCESS_TIMEOUT_SEC,
            interval_sec=0.2,
            failure=lambda: f"focus warm-up: the pool did not start the hung server again\n{describe()}",
        )
        assert len(spawned_pids(spawn_log)) > len(released_with), f"focus warm-up: no new start\n{describe()}"
        released_again_with = _leave_and_wait_for_release(client, page, spawn_log, timeline, describe, label="focus warm-up")
        assert_quiet_and_clean(released_again_with, label="focus warm-up")

    try:
        turn = ask_in_new_chat(
            ui_url,
            api_url,
            tmp_path,
            e2e_resource_ledger,
            agent_id,
            f"e2ecancel{suffix}",
            prompt=ping_prompt(HEALTHY_NAME),
            step_prefix=tool_step_prefix(HEALTHY_NAME),
            composing=leave_twice,
        )
    finally:
        print(f"E2E_MCP_TIMELINE: {timeline.stop()}", flush=True)
    report("cancel", turn, (_HUNG_NAME,))
    assert_tool_result_relayed(turn)
    assert give_up_marker(_HUNG_NAME) in turn.log, f"the turn's own build did not give the hung server up:\n{turn.log[-3000:]}"

    # One start of the hung server at a time at most: more would be starts that nobody released.
    alive = settle_to_one_start(spawn_log, timeout_sec=30.0)
    print(f"E2E_MCP_SPAWNS: total={len(spawned_pids(spawn_log))} alive={alive}", flush=True)
    assert len(alive) <= 1, f"hung server processes piled up: {alive}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_leaving_the_composer_after_sending_keeps_the_turn(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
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
    offset = log_offset(api_url)
    timeline = _Timeline(spawn_log)

    def leave_while_the_turn_waits(client: ChromeMcpClient, page: McpPage) -> None:
        describe = _describer(client, page, timeline, offset, api_url)
        prewarm_requests(client, page)  # starts the recorder before the cancel it should see
        timeline.mark("message sent")
        poll(
            lambda: alive_pids(spawn_log) or None,
            timeout_sec=_HUNG_PROCESS_TIMEOUT_SEC,
            interval_sec=0.2,
            failure=lambda: f"the chat's warm-up never started the hung server\n{describe()}",
        )
        _leave_and_wait_for_release(client, page, spawn_log, timeline, describe, label="after sending")

    try:
        turn = ask_in_new_chat(
            ui_url,
            api_url,
            tmp_path,
            e2e_resource_ledger,
            agent_id,
            f"e2esend{suffix}",
            prompt=ping_prompt(HEALTHY_NAME),
            step_prefix=tool_step_prefix(HEALTHY_NAME),
            after_send=leave_while_the_turn_waits,
        )
    finally:
        print(f"E2E_MCP_TIMELINE: {timeline.stop()}", flush=True)
    report("send-then-leave", turn, (_HUNG_NAME,))
    assert_tool_result_relayed(turn)
    assert give_up_marker(_HUNG_NAME) in turn.log, f"the turn's own build did not give the hung server up:\n{turn.log[-3000:]}"

    alive = settle_to_one_start(spawn_log, timeout_sec=30.0)
    print(f"E2E_MCP_SPAWNS: total={len(spawned_pids(spawn_log))} alive={alive}", flush=True)
    assert len(alive) <= 1, f"hung server processes piled up: {alive}"
