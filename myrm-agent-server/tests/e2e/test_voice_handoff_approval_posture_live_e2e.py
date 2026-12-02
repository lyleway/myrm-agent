"""Live E2E: the background task a slow voice turn is handed to keeps the approval policy the user saved.

A voice turn the agent cannot finish within the supervisor's 15 seconds is cancelled, announced as moved to the background and
continued by a kanban worker. That worker is judged under the policy the voice turn was. A user who asked to be asked before a
shell command changes anything is asked by the worker too, so its task stops as ``blocked`` for a person and the command does
not run. A user who switched YOLO on is not stopped. After the handoff the user hears the notice once and neither an apology nor
an ``agent_error`` follows it, and the background tasks panel lists a task that stopped for an approval as ``blocked``.

A task that stopped for approval goes on once the user does what its reason says: allows the command in the security policy and
moves the task back to ready. Its worker then runs under the policy as saved now, and the chat is told once more, that it
finished.

A session spoken in Chinese is answered in Chinese: the handoff notice, and the chat notice of the task that stopped, headline and
reason both, which the task's ``locale`` selects. The task row keeps the English sentence the kanban page matches.

What is real and what stands in, and how a turn is driven, is in ``tests/support/voice_handoff_live.py``.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_voice_handoff_approval_posture_live_e2e.py
"""

from __future__ import annotations

import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON
from tests.support.chrome_mcp_e2e import get_e2e_api_url, http_json
from tests.support.hitl_live_e2e import pin_private_yolo_mode
from tests.support.voice_handoff_live import (
    json_object,
    panel_status,
    slow_voice_turn,
    wait_for_the_notice,
    wait_for_the_worker_to_stop,
)


@pytest.fixture
def sandbox_writable_dir() -> Iterator[Path]:
    """A directory a shell command of the agent may write to: its sandbox allows ``/tmp`` but not pytest's ``$TMPDIR``."""
    with tempfile.TemporaryDirectory(prefix="voice-handoff-", dir="/tmp") as directory:
        yield Path(directory).resolve()


@pytest.fixture(autouse=True)
def _seal_live_http_bootstrap(_chrome_e2e_item_runtime: object | None) -> None:
    """No page is ever opened (the test speaks HTTP and one WebSocket), so the bootstrap phase has nothing left to wait for.

    A ``*_chrome_e2e.py`` module leaves the bootstrap-to-BODY transition to the page helpers; this module owns no page, which
    its ``_live_e2e`` name says, and seals the phase itself.
    """
    _ = _chrome_e2e_item_runtime
    try:
        from e2e_session_runtime.lifecycle import complete_bootstrap_phase

        complete_bootstrap_phase(phase_label="live_http_no_browser")
    except ImportError:
        pass


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_handed_off_voice_task_stops_for_the_approval_the_user_asked_for(sandbox_writable_dir: Path) -> None:
    turn = slow_voice_turn(sandbox_writable_dir, yolo=False)

    assert turn.task.get("status") == "blocked", f"the worker went on without the approval the saved policy asks for: {turn.task}"
    assert turn.task.get("block_kind") == "human", f"the block does not wait for a person: {turn.task}"
    assert turn.task.get("blocked_reason") == APPROVAL_NEEDED_BLOCK_REASON, f"the block does not say why: {turn.task}"
    assert not turn.branch_exists, "the command ran although nobody approved it"
    assert panel_status(get_e2e_api_url(), str(turn.task["task_id"])) == "blocked", "the panel does not list the task as blocked"
    assert turn.notice is not None, f"the source chat was not told that the task is blocked: {turn.task}"
    assert APPROVAL_NEEDED_BLOCK_REASON in str(turn.notice.get("content")), f"the notice does not say why: {turn.notice}"


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_handed_off_voice_task_runs_unattended_when_the_user_switched_yolo_on(sandbox_writable_dir: Path) -> None:
    turn = slow_voice_turn(sandbox_writable_dir, yolo=True)

    assert turn.task.get("blocked_reason") != APPROVAL_NEEDED_BLOCK_REASON, (
        f"the worker asked for the approval the user had switched off: {turn.task}"
    )
    assert turn.branch_exists, f"the command did not run although nothing asked for approval: {turn.task}"


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_blocked_voice_task_goes_on_and_tells_the_chat_once_the_user_allows_the_command(sandbox_writable_dir: Path) -> None:
    turn = slow_voice_turn(sandbox_writable_dir, yolo=False)
    task_id = str(turn.task["task_id"])
    assert turn.task.get("blocked_reason") == APPROVAL_NEEDED_BLOCK_REASON and not turn.branch_exists, (
        f"the task did not stop for the approval first: {turn.task}"
    )

    # What the blocked task asks of the user: allow the command in the security policy, then continue.
    api = get_e2e_api_url()
    pin_private_yolo_mode(api)
    http_json("POST", f"{api}/api/v1/kanban/tasks/{task_id}/move", {"status": "ready"})
    task = wait_for_the_worker_to_stop(api, task_id)

    assert task.get("status") == "completed", f"the task did not go on after the user allowed the command: {task}"
    assert turn.branch_exists, f"the command did not run after the user allowed it: {task}"
    assert wait_for_the_notice(api, turn.chat_id, task_id, "completed") is not None, (
        f"the chat was not told that the task went on and finished: {task}"
    )


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_blocked_voice_task_of_a_chinese_session_is_told_to_the_chat_in_chinese(sandbox_writable_dir: Path) -> None:
    turn = slow_voice_turn(sandbox_writable_dir, yolo=False, chinese=True)

    assert json_object(turn.task.get("metadata")).get("locale") == "zh-CN", f"the task lost the session language: {turn.task}"
    assert turn.task.get("status") == "blocked", f"the worker went on without the approval the saved policy asks for: {turn.task}"
    assert turn.notice is not None, f"the source chat was not told that the task is blocked: {turn.task}"
    content = str(turn.notice.get("content"))
    assert "后台任务已阻塞" in content, f"the notice is not in the language of the session: {turn.notice}"
    assert "Background task blocked" not in content, f"the notice is in English: {turn.notice}"
    assert turn.task.get("blocked_reason") == APPROVAL_NEEDED_BLOCK_REASON, f"the block does not say why: {turn.task}"
    assert "有操作需要审批" in content, f"the notice does not say why in the language of the session: {turn.notice}"
    assert APPROVAL_NEEDED_BLOCK_REASON not in content, f"the reason in the notice is in English: {turn.notice}"
