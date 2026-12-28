"""Chrome LIVE E2E: a user asks in the chat for a command to run in the background, and what a finished job shows.

Real business flow, no API shortcut for the turn:

    user types the request in the composer and presses send -> the live model starts the command in the background with the bash tool

    log:    the command prints three lines and ends at once
        the job is finished at its own end with its whole log kept, and the panel row opens that log
    time:   the command runs for two seconds and ends
        the Runs page shows how long it ran, and shows the same time when it is opened again later
    asked:  the command ends at once and the live registry forgets the job five minutes later (this node takes about seven minutes)
        the user asks the agent for the job's output -> the agent is told how the job ended and where its log is, and does not run it again

Formal run (one node per launch)::

    MYRM_E2E_LANE=LIVE_AGENT ./myrm-dev test --detach -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_background_job_lifecycle_live_chrome_e2e.py::<node>
"""

from __future__ import annotations

import re
import time
import uuid
from pathlib import Path

import pytest

from tests.support.chrome_approval_turn import run_one_turn
from tests.support.chrome_background_jobs import (
    REPLY_WAIT_SECONDS,
    cancel_tasks,
    live_request,
    log_text,
    task_rows,
    wait_for_task,
    wait_until_the_registry_has_dropped,
)
from tests.support.chrome_background_panel import open_background_tasks_panel, open_log_of_job_from_panel
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json
from tests.support.chrome_runs_page import show_run_on_runs_page
from tests.support.chrome_skill_hooks_composer import drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import DONE_TOKEN, SkillChat
from tests.support.chrome_skill_hooks_observe import wait_completed_assistant_reply_containing
from tests.support.e2e_runtime_guard import E2EResourceLedger

# A command that prints three lines ends within moments; a finish time far from its start is the time of a later read.
_SHORT_JOB_SECONDS = 30.0
_PRINTED_NUMBERS = (1, 2, 3)
# The command of the Runs page node sleeps this long, so the job cannot have run for less.
_SLEEP_SECONDS = 2
# Well above the sleep and well below the wait for the model's reply: a run time near it is the time of a later read.
_RUN_TIME_LIMIT_SECONDS = 8.0
# The page rounds a run time to a tenth of a second and the list cuts the milliseconds off.
_SHOWN_TIME_TOLERANCE_SECONDS = 0.06
# The run time is fixed when the job ends: what the page shows must not move while the user is away.
_AWAY_FROM_THE_PAGE_SECONDS = 5.0
_ASKED_TOKEN = "HOOKS-E2E-ASKED"


def _print_numbered_lines_command(marker: str) -> str:
    """Prints ``<marker>-1`` to ``<marker>-3``; the lines are built at run time, so the row's command text never spells one out."""
    numbers = " ".join(str(number) for number in _PRINTED_NUMBERS)
    return f"for n in {numbers}; do printf '%s-%s\\n' {marker} \"$n\"; done"


def _ask_about_the_job(pid: int) -> str:
    """What a user would type to have the agent look the job up with the process tool, once, and nothing more."""
    return (
        f"Call the bash_process_tool once, with action=output and pid={pid}. Run nothing else. "
        f"When it has answered, reply with {_ASKED_TOKEN} and then its answer, copied word for word."
    )


def _seconds(shown: str) -> float:
    """A run time under a minute as the Runs page writes it, such as ``2.1s``."""
    assert re.fullmatch(r"\d+(\.\d)?s", shown), f"a job of about {_SLEEP_SECONDS}s shows the run time {shown!r}"
    return float(shown.removesuffix("s"))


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
        task_id = wait_for_task(api_base, probe.chat_id, status="completed")
        started.append(task_id)
        row = http_json("GET", f"{api_base}/api/v1/background-tasks/{task_id}")
        assert isinstance(row, dict), row
        assert row.get("exit_code") == 0, row

        created_at, completed_at = row.get("created_at"), row.get("completed_at")
        assert isinstance(created_at, (int, float)) and isinstance(completed_at, (int, float)), row
        assert 0 <= completed_at - created_at < _SHORT_JOB_SECONDS, f"the finish time is not the job's own end: {row!r}"

        log_ref = row.get("vault_log_ref")
        assert isinstance(log_ref, str) and log_ref, f"the job printed {len(lines)} lines and kept no log: {row!r}"
        log = log_text(api_base, probe.chat_id, log_ref)
        positions = [log.find(line) for line in lines]
        assert -1 not in positions and positions == sorted(positions), f"the log lacks a printed line: {log[:400]!r}"
        assert log.count(marker) == len(lines), f"the log holds more than the printed lines: {log[:400]!r}"

        wait_completed_assistant_reply_containing(probe.chat_id, api_base, DONE_TOKEN, timeout_sec=REPLY_WAIT_SECONDS)
        open_background_tasks_panel(client, page)
        open_log_of_job_from_panel(client, page, marker=marker, line=lines[-1])

    try:
        run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "bgshort",
            live_request(_print_numbered_lines_command(marker), then=f"reply with exactly: {DONE_TOKEN}"),
            read_the_log,
            asks_approval=False,
        )
    finally:
        cancel_tasks(api_base, started)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_runs_page_shows_how_long_a_job_the_agent_started_ran(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
    api_base = get_e2e_api_url()
    marker = f"runtime-{uuid.uuid4().hex[:8]}"
    started: list[str] = []

    def read_the_run_time(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        task_id = wait_for_task(api_base, probe.chat_id, status="completed")
        started.append(task_id)
        wait_completed_assistant_reply_containing(probe.chat_id, api_base, DONE_TOKEN, timeout_sec=REPLY_WAIT_SECONDS)
        row = http_json("GET", f"{api_base}/api/v1/background-tasks/{task_id}")
        assert isinstance(row, dict), row
        created_at, completed_at = row.get("created_at"), row.get("completed_at")
        assert isinstance(created_at, (int, float)) and isinstance(completed_at, (int, float)), row
        ran_for = completed_at - created_at
        assert _SLEEP_SECONDS <= ran_for < _RUN_TIME_LIMIT_SECONDS, f"the job's run time is not what its command took: {row!r}"

        shown = show_run_on_runs_page(client, page, marker=marker)
        assert shown.duration is not None, f"the Runs page shows no run time for a job that has ended: {shown!r}"
        assert abs(_seconds(shown.duration) - ran_for) <= _SHOWN_TIME_TOLERANCE_SECONDS, (
            f"the Runs page shows {shown.duration!r} for a job that ran {ran_for:.3f}s: {row!r}"
        )

        time.sleep(_AWAY_FROM_THE_PAGE_SECONDS)
        later = show_run_on_runs_page(client, page, marker=marker)
        print(
            f"E2E_RUNS_PAGE_RUN_TIME: the job ran {ran_for:.3f}s; shown {shown.duration!r}, then {later.duration!r}", flush=True
        )
        assert later.duration == shown.duration, f"the run time moved from {shown.duration!r} to {later.duration!r}"

    try:
        run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "bgruntime",
            live_request(f"sleep {_SLEEP_SECONDS} && echo {marker}", then=f"reply with exactly: {DONE_TOKEN}"),
            read_the_run_time,
            asks_approval=False,
        )
    finally:
        cancel_tasks(api_base, started)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_agent_asking_after_a_job_the_registry_has_forgotten_is_told_how_it_ended(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()
    marker = f"forgot-{uuid.uuid4().hex[:8]}"
    started: list[str] = []
    ended: dict[str, object] = {}
    asked: list[str] = []

    def note_the_ended_job(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        task_id = wait_for_task(api_base, probe.chat_id, status="completed")
        started.append(task_id)
        wait_completed_assistant_reply_containing(probe.chat_id, api_base, DONE_TOKEN, timeout_sec=REPLY_WAIT_SECONDS)
        row = http_json("GET", f"{api_base}/api/v1/background-tasks/{task_id}")
        assert isinstance(row, dict), row
        ended.update(row)

    try:
        probe = run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "bgforgot",
            live_request(f"echo {marker}", then=f"reply with exactly: {DONE_TOKEN}"),
            note_the_ended_job,
            asks_approval=False,
        )
        pid, completed_at, log_ref = ended.get("pid"), ended.get("completed_at"), ended.get("vault_log_ref")
        assert isinstance(pid, int) and isinstance(completed_at, (int, float)), ended
        assert isinstance(log_ref, str) and log_ref, f"the job printed a line and kept no log: {ended!r}"

        wait_until_the_registry_has_dropped(float(completed_at))

        def ask_after_it(client: ChromeMcpClient, page: McpPage) -> None:
            asked.append(
                wait_completed_assistant_reply_containing(probe.chat_id, api_base, _ASKED_TOKEN, timeout_sec=REPLY_WAIT_SECONDS)
            )

        drive_chat_turn(get_e2e_ui_url(), probe, _ask_about_the_job(pid), invoke_skill=False, while_open=ask_after_it)

        # What the model read from the tool, as it copied it into its reply: the chat stores no tool result.
        reply = " ".join(asked[0].split())
        told = (f"pid={pid}", "finished", "exit code 0", "no longer listed", log_ref.rsplit("/", 1)[-1])
        missing = [words for words in told if words not in reply]
        assert not missing, f"the agent was not told how the job ended ({missing}); it replied {reply!r}"
        runs = [row for row in task_rows(api_base, probe.chat_id) if marker in str(row.get("prompt"))]
        assert len(runs) == 1, f"the agent ran the command again: {runs!r}"
    finally:
        cancel_tasks(api_base, started)
