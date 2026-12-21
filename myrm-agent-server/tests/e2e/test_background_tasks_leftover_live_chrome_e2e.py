"""Chrome LIVE E2E: a user asks in the chat for a command to run in the background, and what happens to the program it starts.

Real business flow, no API shortcut for the turn:

    user types the request in the composer and presses send -> the live model starts the command in the background with the bash tool

    leftover:   the command ends and the program it started keeps running
        panel: the background tasks panel of the same page says so -> user presses the stop button
        sidebar: the answer is complete -> user deletes the chat from the sidebar
        either way the program is gone from the process table and the job no longer reports it
    short:      the command prints three lines and ends at once
        the job is finished at its own end with its whole log kept, and the panel row opens that log
    running:    the command is the program, and it runs on
        sidebar: the user deletes one of two chats that each run one -> only the deleted chat's program ends
        sidebar, mid-answer: the user deletes the chat they have open while the model still writes -> its program ends
        stop: the user presses Stop while the model still writes its answer -> the program keeps running

Formal run (one node per launch)::

    MYRM_E2E_LANE=LIVE_AGENT ./myrm-dev test --detach -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_background_tasks_leftover_live_chrome_e2e.py::<node>
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlencode

import pytest

from tests.support.chrome_approval_turn import LONG_LIST_ANSWER, STOP_LIST_ANSWER, run_one_turn
from tests.support.chrome_background_panel import (
    open_background_tasks_panel,
    open_log_of_job_from_panel,
    stop_leftover_from_panel,
    wait_api_row,
    wait_for_leftover_hint,
    wait_marker_gone,
    wait_until_leftover_gone,
)
from tests.support.chrome_chat_page_observe import (
    last_completion_status,
    turn_state,
    wait_until_not_streaming,
    wait_until_the_turn_ends,
)
from tests.support.chrome_chat_page_stop import press_stop
from tests.support.chrome_chat_trash import SeededChat, soft_delete_from_sidebar, trashed_ids
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, http_json
from tests.support.chrome_skill_hooks_live_e2e import DONE_TOKEN, SkillChat
from tests.support.chrome_skill_hooks_observe import (
    backend_log_since,
    wait_completed_assistant_reply_containing,
)
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.marked_command_lines import leave_one_child_command, processes_with_marker, run_for_a_while_command

_PANEL_CHILD_LIFETIME_SECONDS = 120
# The program outlives the whole test, so only what the node does to its chat can be what ends it.
_OUTLIVES_THE_TEST_SECONDS = 600
_RUN_WAIT_SECONDS = 240.0
_REPLY_WAIT_SECONDS = 120.0
_POLL_SECONDS = 1.0
# The answer of the Stop node has bullets on screen when Stop lands: the run is writing, not starting.
_BULLETS_BEFORE_STOP = 5
# Longer than the five seconds a stopped job gets to leave before it is killed: whatever Stop would end is gone by then.
_STOP_SETTLE_SECONDS = 8.0
_STOPPED_TURN_STORED_SECONDS = 30.0
_LOG_LINES_READ = 5000
# A command that prints three lines ends within moments; a finish time far from its start is the time of a later read.
_SHORT_JOB_SECONDS = 30.0
_PRINTED_NUMBERS = (1, 2, 3)
_LOG_PAGE_LINES = 500
# Level field of a backend log line, as in "<logger> - ERROR - [-] <message>".
_PROBLEM_LEVELS = (" - ERROR - ", " - WARNING - ")


def _print_numbered_lines_command(marker: str) -> str:
    """Prints ``<marker>-1`` to ``<marker>-3``; the lines are built at run time, so the row's command text never spells one out."""
    return f"python3 -c \"import sys; [print(sys.argv[1] + '-' + str(n)) for n in {_PRINTED_NUMBERS}]\" {marker}"


def _request(command: str, *, then: str) -> str:
    """What a user would type: the command, started in the background, then what the reply should be."""
    return (
        "Run this command with the bash tool in the background (run_in_background=true), exactly once, "
        f"copied exactly: {command} Run nothing else. When it has been started, {then}"
    )


def _task_rows(api_base: str, chat_id: str) -> list[dict[str, object]]:
    payload = http_json("GET", f"{api_base}/api/v1/background-tasks")
    assert isinstance(payload, dict)
    return [row for row in payload.get("tasks", []) if isinstance(row, dict) and row.get("chat_id") == chat_id]


def _wait_for_task(api_base: str, chat_id: str, *, status: str, left_a_program: bool = False) -> str:
    """The id of this chat's shell job that has ``status`` and, when asked, left a program running after its own end."""
    deadline = time.monotonic() + _RUN_WAIT_SECONDS
    rows: list[dict[str, object]] = []
    while time.monotonic() < deadline:
        rows = _task_rows(api_base, chat_id)
        for row in rows:
            leftover = row.get("leftover_processes")
            has_program = isinstance(leftover, int) and leftover > 0
            if row.get("kind") == "shell" and row.get("status") == status and (has_program or not left_a_program):
                return str(row["task_id"])
        time.sleep(_POLL_SECONDS)
    raise AssertionError(
        f"no {status} shell job of chat {chat_id} (left a program running: {left_a_program}) within {_RUN_WAIT_SECONDS}s; rows={rows!r}"
    )


def _task_status(api_base: str, chat_id: str, task_id: str) -> str | None:
    """How the chat's job is listed; ``None`` once it is not listed any more."""
    return next((str(row["status"]) for row in _task_rows(api_base, chat_id) if row.get("task_id") == task_id), None)


def _wait_until_not_running(api_base: str, chat_id: str, task_id: str, *, timeout_sec: float = 15.0) -> str | None:
    deadline = time.monotonic() + timeout_sec
    status = _task_status(api_base, chat_id, task_id)
    while status == "running" and time.monotonic() < deadline:
        time.sleep(_POLL_SECONDS)
        status = _task_status(api_base, chat_id, task_id)
    assert status != "running", f"job {task_id} of chat {chat_id} still runs {timeout_sec}s after its chat was deleted"
    return status


def _cancel_tasks(api_base: str, task_ids: list[str]) -> None:
    """Whatever a failed run left behind; a job that is already finished and clean answers 400."""
    for task_id in task_ids:
        url = f"{api_base}/api/v1/background-tasks/{task_id}/cancel"
        http_json("POST", url, expected_statuses=frozenset({200, 201, 400}))


def _log_text(api_base: str, chat_id: str, log_ref: str) -> str:
    """What the panel's log drawer shows for the job: the file ``log_ref`` names, as the evicted-output API serves it."""
    query = urlencode({"chat_id": chat_id, "filename": log_ref.rsplit("/", 1)[-1], "offset": 0, "limit": _LOG_PAGE_LINES})
    payload = http_json("GET", f"{api_base}/api/v1/files/evicted?{query}")
    assert isinstance(payload, dict), payload
    return str(payload.get("content") or "")


def _sidebar_entry(chat_id: str) -> SeededChat:
    return SeededChat(chat_id=chat_id, title="", pins=(), bookmark_label="")


def _problem_lines_naming(api_base: str, log_offset: int, *needles: str) -> list[str]:
    """The backend's warnings and errors since ``log_offset`` that name one of the needles: what ending the jobs broke."""
    log = backend_log_since(api_base, log_offset, limit=_LOG_LINES_READ)
    problems = (line for line in log.splitlines() if any(level in line for level in _PROBLEM_LEVELS))
    return [line for line in problems if any(needle in line for needle in needles)]


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_program_the_agent_left_running_is_stopped_from_the_panel(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()
    marker = f"leftover-{uuid.uuid4().hex[:8]}"
    started: list[str] = []

    def stop_from_the_panel(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        task_id = _wait_for_task(api_base, probe.chat_id, status="completed", left_a_program=True)
        started.append(task_id)
        assert len(processes_with_marker(marker)) == 1, "the job reports a program left running, the process table has none"

        open_background_tasks_panel(client, page)
        wait_for_leftover_hint(client, page)
        stop_leftover_from_panel(client, page)

        wait_marker_gone(marker)
        wait_api_row(api_base, task_id, leftover=0)
        wait_until_leftover_gone(client, page)

    try:
        run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "bgleft",
            _request(
                leave_one_child_command(marker, lifetime_seconds=_PANEL_CHILD_LIFETIME_SECONDS),
                then=f"reply with exactly: {DONE_TOKEN}",
            ),
            stop_from_the_panel,
            asks_approval=False,
        )
    finally:
        _cancel_tasks(api_base, started)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_program_the_agent_left_running_ends_with_the_chat_deleted_from_the_sidebar(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()
    marker = f"leftdel-{uuid.uuid4().hex[:8]}"
    started: list[str] = []

    def delete_from_the_sidebar(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        task_id = _wait_for_task(api_base, probe.chat_id, status="completed", left_a_program=True)
        started.append(task_id)
        wait_completed_assistant_reply_containing(probe.chat_id, api_base, DONE_TOKEN, timeout_sec=_REPLY_WAIT_SECONDS)
        assert len(processes_with_marker(marker)) == 1, "the job reports a program left running, the process table has none"

        soft_delete_from_sidebar(client, page, chat_url, _sidebar_entry(probe.chat_id))

        assert probe.chat_id in trashed_ids(api_base), "the sidebar's Delete did not move the chat to the trash"
        wait_marker_gone(marker)
        wait_api_row(api_base, task_id, leftover=0)

    try:
        run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "bgleftdel",
            _request(
                leave_one_child_command(marker, lifetime_seconds=_OUTLIVES_THE_TEST_SECONDS),
                then=f"reply with exactly: {DONE_TOKEN}",
            ),
            delete_from_the_sidebar,
            asks_approval=False,
        )
    finally:
        _cancel_tasks(api_base, started)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_job_the_agent_started_that_ends_at_once_keeps_its_whole_log_and_its_finish_time(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()
    marker = f"slog-{uuid.uuid4().hex[:8]}"
    lines = [f"{marker}-{number}" for number in _PRINTED_NUMBERS]
    started: list[str] = []

    def read_the_log(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        task_id = _wait_for_task(api_base, probe.chat_id, status="completed")
        started.append(task_id)
        row = http_json("GET", f"{api_base}/api/v1/background-tasks/{task_id}")
        assert isinstance(row, dict), row
        assert row.get("exit_code") == 0, row

        created_at, completed_at = row.get("created_at"), row.get("completed_at")
        assert isinstance(created_at, (int, float)) and isinstance(completed_at, (int, float)), row
        assert 0 <= completed_at - created_at < _SHORT_JOB_SECONDS, f"the finish time is not the job's own end: {row!r}"

        log_ref = row.get("vault_log_ref")
        assert isinstance(log_ref, str) and log_ref, f"the job printed {len(lines)} lines and kept no log: {row!r}"
        log = _log_text(api_base, probe.chat_id, log_ref)
        positions = [log.find(line) for line in lines]
        assert -1 not in positions and positions == sorted(positions), f"the log lacks a printed line: {log[:400]!r}"
        assert log.count(marker) == len(lines), f"the log holds more than the printed lines: {log[:400]!r}"

        wait_completed_assistant_reply_containing(probe.chat_id, api_base, DONE_TOKEN, timeout_sec=_REPLY_WAIT_SECONDS)
        open_background_tasks_panel(client, page)
        open_log_of_job_from_panel(client, page, marker=marker, line=lines[-1])

    try:
        run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "bgshort",
            _request(_print_numbered_lines_command(marker), then=f"reply with exactly: {DONE_TOKEN}"),
            read_the_log,
            asks_approval=False,
        )
    finally:
        _cancel_tasks(api_base, started)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_deleting_a_chat_from_the_sidebar_ends_its_running_job_and_not_the_job_of_another_chat(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()
    doomed_marker = f"rundel-{uuid.uuid4().hex[:8]}"
    bystander_marker = f"runkeep-{uuid.uuid4().hex[:8]}"
    started: list[str] = []
    jobs: dict[str, str] = {}

    def request_for(marker: str) -> str:
        command = run_for_a_while_command(marker, lifetime_seconds=_OUTLIVES_THE_TEST_SECONDS)
        return _request(command, then=f"reply with exactly: {DONE_TOKEN}")

    def watch_job(marker: str) -> Callable[[ChromeMcpClient, McpPage, SkillChat, str], None]:
        def watch(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
            task_id = _wait_for_task(api_base, probe.chat_id, status="running")
            started.append(task_id)
            jobs[probe.chat_id] = task_id
            wait_completed_assistant_reply_containing(probe.chat_id, api_base, DONE_TOKEN, timeout_sec=_REPLY_WAIT_SECONDS)
            assert processes_with_marker(marker), "the job is listed as running, the process table has no such program"

        return watch

    doomed_dir = tmp_path / "doomed"
    bystander_dir = tmp_path / "bystander"
    doomed_dir.mkdir()
    bystander_dir.mkdir()

    try:
        doomed = run_one_turn(
            doomed_dir,
            e2e_resource_ledger,
            "bgrundel",
            request_for(doomed_marker),
            watch_job(doomed_marker),
            asks_approval=False,
        )

        def delete_the_first_chat(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
            watch_job(bystander_marker)(client, page, probe, chat_url)

            soft_delete_from_sidebar(client, page, chat_url, _sidebar_entry(doomed.chat_id))

            assert doomed.chat_id in trashed_ids(api_base), "the sidebar's Delete did not move the chat to the trash"
            wait_marker_gone(doomed_marker)
            status = _wait_until_not_running(api_base, doomed.chat_id, jobs[doomed.chat_id])
            print(f"E2E_RUNNING_JOB_AFTER_DELETE: listed as {status!r}", flush=True)
            assert processes_with_marker(bystander_marker), "deleting one chat ended the program of another chat"
            assert _task_status(api_base, probe.chat_id, jobs[probe.chat_id]) == "running"
            job_id = jobs[doomed.chat_id].removeprefix("shell:")
            broken = _problem_lines_naming(api_base, probe.log_offset, doomed.chat_id, job_id)
            assert not broken, f"ending the deleted chat's job logged problems: {broken[:5]}"

        run_one_turn(
            bystander_dir,
            e2e_resource_ledger,
            "bgrunkeep",
            request_for(bystander_marker),
            delete_the_first_chat,
            asks_approval=False,
        )
    finally:
        _cancel_tasks(api_base, started)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_deleting_the_open_chat_while_the_agent_is_still_writing_ends_its_running_job(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()
    marker = f"rundelmid-{uuid.uuid4().hex[:8]}"
    started: list[str] = []

    def delete_while_the_answer_is_written(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        task_id = _wait_for_task(api_base, probe.chat_id, status="running")
        started.append(task_id)
        assert processes_with_marker(marker), "the job is listed as running, the process table has no such program"
        assert turn_state(probe).get("running") is True, "the run had finished before the chat was deleted"

        soft_delete_from_sidebar(client, page, chat_url, _sidebar_entry(probe.chat_id))

        assert probe.chat_id in trashed_ids(api_base), "the sidebar's Delete did not move the chat to the trash"
        wait_marker_gone(marker)
        _wait_until_not_running(api_base, probe.chat_id, task_id)

    try:
        run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "bgrundelmid",
            _request(run_for_a_while_command(marker, lifetime_seconds=_OUTLIVES_THE_TEST_SECONDS), then=LONG_LIST_ANSWER),
            delete_while_the_answer_is_written,
            asks_approval=False,
        )
    finally:
        _cancel_tasks(api_base, started)


def _stored_stopped_turn(probe: SkillChat) -> object:
    """How the stopped turn ended; the turn is stored a moment after the server reports no run any more."""
    deadline = time.monotonic() + _STOPPED_TURN_STORED_SECONDS
    while True:
        try:
            return last_completion_status(probe)
        except AssertionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(_POLL_SECONDS)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_job_the_agent_started_keeps_running_when_the_user_presses_stop(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()
    marker = f"runstop-{uuid.uuid4().hex[:8]}"
    started: list[str] = []

    def press_stop_while_the_answer_is_written(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        task_id = _wait_for_task(api_base, probe.chat_id, status="running")
        started.append(task_id)
        assert processes_with_marker(marker), "the job is listed as running, the process table has no such program"

        press_stop(client, page, min_bullets=_BULLETS_BEFORE_STOP, require_controller=False)
        wait_until_not_streaming(client, page)
        wait_until_the_turn_ends(probe)
        assert _stored_stopped_turn(probe) == "cancelled", "the turn did not end as stopped, so Stop was not what ended it"

        deadline = time.monotonic() + _STOP_SETTLE_SECONDS
        while time.monotonic() < deadline:
            assert processes_with_marker(marker), "Stop ended the program the agent had started"
            assert _task_status(api_base, probe.chat_id, task_id) == "running", "Stop changed the state of the job"
            time.sleep(_POLL_SECONDS)

    try:
        run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "bgrunstop",
            _request(
                run_for_a_while_command(marker, lifetime_seconds=_OUTLIVES_THE_TEST_SECONDS),
                then=STOP_LIST_ANSWER,
            ),
            press_stop_while_the_answer_is_written,
            asks_approval=False,
        )
    finally:
        _cancel_tasks(api_base, started)
