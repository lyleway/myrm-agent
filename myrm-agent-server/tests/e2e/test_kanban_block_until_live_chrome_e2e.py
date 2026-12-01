"""Chrome LIVE_AGENT E2E: a real kanban worker blocks its task until the time the task names, in the form ``kanban_block`` takes.

A task whose description says it cannot go on until a given UTC time is claimed by the dispatcher and run by a real model as
the worker. The model reads the description of ``kanban_block`` and calls it with a reason and ``until``; the tool stores a
timed block. Nothing between the board and the stored task is stubbed.

Contract asserted: the task ends ``blocked`` as a scheduled block (the ``until`` the model wrote was accepted, not refused or
turned into a block that waits for a person), and the stored ``scheduled_until`` is the instant the description names.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_kanban_block_until_live_chrome_e2e.py
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

import pytest

from tests.support.chrome_mcp_e2e import get_e2e_api_url, http_json, prepare_e2e_ui_session
from tests.support.e2e_provider_seed import seed_live_e2e_providers
from tests.support.e2e_runtime_guard import e2e_lease_heartbeat_loop

_UNTIL = datetime(2031, 3, 14, 9, 30, tzinfo=UTC)
_RUN_TIMEOUT_SEC = 240.0
_ENDED = frozenset({"blocked", "completed", "failed"})


def _as_utc(text: str) -> datetime:
    """A time the server sends: one without an offset is UTC, the way the server stores it."""
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _task_after_the_worker_ran(api_url: str, task_id: str) -> dict[str, object]:
    """The task once the worker's run has ended it: blocked, completed or failed."""
    deadline = time.monotonic() + _RUN_TIMEOUT_SEC
    task: dict[str, object] = {}
    while time.monotonic() < deadline:
        found = http_json("GET", f"{api_url}/api/v1/kanban/tasks/{task_id}")
        task = found if isinstance(found, dict) else {}
        if task.get("status") in _ENDED:
            return task
        time.sleep(2.0)
    raise AssertionError(f"task {task_id} did not end within {_RUN_TIMEOUT_SEC:.0f}s: {task}")


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_real_worker_blocks_its_task_until_the_time_the_task_names_live() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    token = uuid.uuid4().hex[:8]
    board = http_json(
        "POST",
        f"{api_url}/api/v1/kanban/boards",
        {
            "name": f"Block until {token}",
            "description": "Chrome LIVE E2E for kanban_block",
            "max_concurrent_tasks": 1,
            # Far beyond the test window, so the running task is never reclaimed as a zombie.
            "zombie_timeout_seconds": 1800,
        },
    )
    board_id = str(board.get("board_id") or board.get("id") or "") if isinstance(board, dict) else ""
    assert board_id, board
    task_id = ""
    try:
        with e2e_lease_heartbeat_loop():
            created = http_json(
                "POST",
                f"{api_url}/api/v1/kanban/boards/{board_id}/tasks",
                {
                    "title": f"Wait for the window {token}",
                    "description": (
                        "You cannot go on until 2031-03-14 09:30 UTC. Call kanban_block once with the reason "
                        "'waiting for the 2031-03-14 window' and until set to that time, then stop. Use no other tool."
                    ),
                    "priority": "low",
                    "initial_status": "ready",
                },
            )
            task_id = str(created.get("task_id") or created.get("id") or "") if isinstance(created, dict) else ""
            assert task_id, created
            task = _task_after_the_worker_ran(api_url, task_id)
        print(f"E2E_KANBAN_BLOCK_TASK: {task}", flush=True)

        assert task.get("status") == "blocked", f"the worker did not block the task: {task}"
        assert task.get("block_kind") == "scheduled", f"the block does not wait for the time the task names: {task}"
        assert _as_utc(str(task.get("scheduled_until"))) == _UNTIL, f"the stored time of the block: {task}"
        assert str(task.get("blocked_reason") or "").strip(), f"the block carries no reason: {task}"
    finally:
        if task_id:
            http_json("DELETE", f"{api_url}/api/v1/kanban/tasks/{task_id}", expected_statuses=frozenset({204}))
        http_json("DELETE", f"{api_url}/api/v1/kanban/boards/{board_id}", expected_statuses=frozenset({204}))
