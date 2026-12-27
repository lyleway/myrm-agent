"""What a live Chrome E2E node asks of the task list once the agent has started a command in the background.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: JSON calls against the isolated runtime's API)

[OUTPUT]
- live_request: the words a user types to have the live model start one command in the background
- task_rows, wait_for_task: this chat's shell jobs as the task list reports them, and the wait for one to reach a state
- cancel_tasks: end whatever a failed node left behind
- wait_until_the_registry_has_dropped: the wait for the live registry to forget a job that has ended
- log_text: what the panel's log drawer shows for a job
- REPLY_WAIT_SECONDS, POLL_SECONDS: how long a node waits for the model's reply, and how often it asks again

[POS]
Shared by tests/e2e/test_background_tasks_leftover_live_chrome_e2e.py (programs a job leaves, jobs that keep running) and
test_background_job_lifecycle_live_chrome_e2e.py (what a finished job shows: its log and its run time).
"""

from __future__ import annotations

import time
from urllib.parse import urlencode

from e2e_core.orchestrator import touch_wall_progress

from tests.support.chrome_mcp_e2e import http_json

REPLY_WAIT_SECONDS = 120.0
POLL_SECONDS = 1.0
_RUN_WAIT_SECONDS = 240.0
# The registry forgets an ended job this long after it ended (``_DEFAULT_REAP_DELAY_SECONDS``); the ledger keeps its row.
_REGISTRY_KEEPS_AN_ENDED_JOB_SECONDS = 300.0
_REAP_MARGIN_SECONDS = 20.0
_PROGRESS_TICK_SECONDS = 10.0
_LOG_PAGE_LINES = 500


def live_request(command: str, *, then: str) -> str:
    """What a user would type: the command, started in the background, then what the reply should be."""
    return (
        "Run this command with the bash tool in the background (run_in_background=true), exactly once, "
        f"copied exactly: {command} Run nothing else. When it has been started, {then}"
    )


def task_rows(api_base: str, chat_id: str) -> list[dict[str, object]]:
    payload = http_json("GET", f"{api_base}/api/v1/background-tasks")
    assert isinstance(payload, dict)
    return [row for row in payload.get("tasks", []) if isinstance(row, dict) and row.get("chat_id") == chat_id]


def wait_for_task(api_base: str, chat_id: str, *, status: str, left_a_program: bool = False) -> str:
    """The id of this chat's shell job that has ``status`` and, when asked, left a program running after its own end."""
    deadline = time.monotonic() + _RUN_WAIT_SECONDS
    rows: list[dict[str, object]] = []
    while time.monotonic() < deadline:
        rows = task_rows(api_base, chat_id)
        for row in rows:
            leftover = row.get("leftover_processes")
            has_program = isinstance(leftover, int) and leftover > 0
            if row.get("kind") == "shell" and row.get("status") == status and (has_program or not left_a_program):
                return str(row["task_id"])
        time.sleep(POLL_SECONDS)
    raise AssertionError(
        f"no {status} shell job of chat {chat_id} (left a program running: {left_a_program}) within {_RUN_WAIT_SECONDS}s; rows={rows!r}"
    )


def cancel_tasks(api_base: str, task_ids: list[str]) -> None:
    """Whatever a failed run left behind; a job that is already finished and clean answers 400."""
    for task_id in task_ids:
        url = f"{api_base}/api/v1/background-tasks/{task_id}/cancel"
        http_json("POST", url, expected_statuses=frozenset({200, 201, 400}))


def log_text(api_base: str, chat_id: str, log_ref: str) -> str:
    """What the panel's log drawer shows for the job: the file ``log_ref`` names, as the evicted-output API serves it."""
    query = urlencode({"chat_id": chat_id, "filename": log_ref.rsplit("/", 1)[-1], "offset": 0, "limit": _LOG_PAGE_LINES})
    payload = http_json("GET", f"{api_base}/api/v1/files/evicted?{query}")
    assert isinstance(payload, dict), payload
    return str(payload.get("content") or "")


def wait_until_the_registry_has_dropped(completed_at: float) -> None:
    """Return once the live registry has forgotten the job that ended at ``completed_at``.

    The wait is on the clock: the task list merges the ledger in, so a forgotten job is listed as before. The coordinator
    is told the node is alive on every tick.
    """
    forgotten_at = completed_at + _REGISTRY_KEEPS_AN_ENDED_JOB_SECONDS + _REAP_MARGIN_SECONDS
    while (remaining := forgotten_at - time.time()) > 0:
        touch_wall_progress(current_node="wait_for_the_registry_to_forget_the_job")
        time.sleep(min(_PROGRESS_TICK_SECONDS, remaining))
