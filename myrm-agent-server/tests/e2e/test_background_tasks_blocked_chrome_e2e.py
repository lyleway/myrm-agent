"""Real Chrome MCP E2E: a voice task that stopped for the user's allowance is a blocked row in the background tasks panel.

The seed stores what a handed-off voice turn leaves when it stops for an approval nobody could give. The panel must show
that task as blocked and waiting for the user: not as failed, not as running, with no stop control on it and an age that
matches the moment it was stored; the API must report the same status the page draws.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from tests.support.chrome_background_panel import background_tasks_panel
from tests.support.chrome_mcp_e2e import get_e2e_api_url, http_json, wait_for_state

_TASK_PROMPT = "Voice E2E blocked task"

# The page speaks the language of the browser, so the row is checked in whichever of the two it was drawn in.
_BLOCKED_LABELS = ("Blocked", "已阻塞")
_FAILED_LABELS = ("Failed", "失败")
_BLOCKED_HINTS = ("Stopped and waiting for you. The chat says why.", "已暂停，等你处理，原因见聊天消息。")
# The task was stored a moment ago: a row that says hours or days is reading the stored time in the wrong zone.
_HOURS_OR_DAYS_AGO = re.compile(r"(hour|day)s? ago|小时前|天前")

# The row of the seeded task as the panel draws it: ready once its blocked hint is shown.
_BLOCKED_ROW_JS = """(() => {
  window.dispatchEvent(new CustomEvent('myrm:background-tasks-changed'));
  const root = document.querySelector('[data-radix-popper-content-wrapper]') || document.body;
  const prompt = __PROMPT__;
  const row = Array.from(root.querySelectorAll('div.px-4.py-3')).find((el) => (el.textContent || '').includes(prompt));
  if (!row) return { ready: false };
  const hint = row.querySelector('[data-testid="background-task-blocked-hint"]');
  const icon = row.querySelector('svg');
  return {
    ready: !!hint,
    text: row.innerText,
    hint: hint ? hint.textContent : '',
    iconClass: icon ? icon.getAttribute('class') || '' : '',
    spinning: !!row.querySelector('.animate-spin'),
    stopButtons: row.querySelectorAll('[data-testid="background-task-cancel"]').length,
  };
})()"""


@contextmanager
def _seeded_blocked_voice_task(api_base: str) -> Iterator[str]:
    """The id of a stored voice task that waits for an approval; the task is deleted through the API on exit."""
    seed = http_json("POST", f"{api_base}/api/v1/background-tasks/test/seed-voice-blocked")
    assert isinstance(seed, dict)
    task_id = str(seed["task_id"])
    try:
        yield task_id
    finally:
        http_json("DELETE", f"{api_base}/api/v1/kanban/tasks/{task_id}", expected_statuses=frozenset({200, 204, 404}))


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.timeout(300)
def test_background_tasks_panel_shows_a_task_waiting_for_the_user_as_blocked() -> None:
    api_base = get_e2e_api_url()
    with _seeded_blocked_voice_task(api_base) as task_id, background_tasks_panel(api_base) as (client, page):
        row = wait_for_state(client, page, _BLOCKED_ROW_JS.replace("__PROMPT__", json.dumps(_TASK_PROMPT)), timeout_sec=60.0)

        assert row.get("ready") is True, row
        row_text = str(row["text"])
        assert any(label in row_text for label in _BLOCKED_LABELS), row
        assert not any(label in row_text for label in _FAILED_LABELS), row
        assert row["hint"] in _BLOCKED_HINTS, row
        assert not _HOURS_OR_DAYS_AGO.search(row_text), row
        assert "amber" in str(row["iconClass"]), row
        assert row["spinning"] is False and row["stopButtons"] == 0, row

        detail = http_json("GET", f"{api_base}/api/v1/background-tasks/{task_id}")
        assert isinstance(detail, dict) and detail["status"] == "blocked", detail
