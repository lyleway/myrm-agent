"""The Runs page as a Chrome E2E file of a finished job sees it: the row of one job and the run time it shows.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: page handles, script evaluation, state waits, the isolated runtime's UI url)

[OUTPUT]
- RunRowView: a row's title and the run time it shows, ``None`` when the row shows none
- show_run_on_runs_page: load the Runs page afresh and read the row of the job whose command carries a marker

[POS]
Shared by tests/e2e/test_background_job_lifecycle_live_chrome_e2e.py.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_ui_url, wait_for_state, warm_ui_route

_RUNS_PATH = "/runs"
_NAVIGATE_TIMEOUT_MS = 90_000
_ROW_WAIT_SECONDS = 60.0

# A row is its title (a truncated span) inside a bordered card; its run time is the span that carries the timer icon.
RUN_ROW_JS = r"""(() => {
  const marker = __MARKER__;
  const bodyLength = (document.body?.innerText || '').length;
  const title = Array.from(document.querySelectorAll('span.truncate')).find((el) => (el.textContent || '').includes(marker));
  if (!title) {
    return { ready: false, bodyLength };
  }
  const row = title.closest('div.rounded-lg');
  const duration = Array.from(row.querySelectorAll('span'))
    .filter((el) => el.querySelector('svg'))
    .map((el) => (el.textContent || '').trim())
    .find((text) => /^\d+(\.\d)?s$|^\d+m \d+s$|^\d+h \d+m$/.test(text));
  return { ready: true, bodyLength, title: title.textContent, duration: duration || null };
})()"""


@dataclass(frozen=True)
class RunRowView:
    title: str
    duration: str | None


def show_run_on_runs_page(client: ChromeMcpClient, page: McpPage, *, marker: str) -> RunRowView:
    """Open the Runs page, a fresh load so the list is read from the server again, and read the row whose title carries ``marker``."""
    warm_ui_route(_RUNS_PATH)
    client.navigate(page, f"{get_e2e_ui_url().rstrip('/')}{_RUNS_PATH}", timeout_ms=_NAVIGATE_TIMEOUT_MS)
    state = wait_for_state(client, page, RUN_ROW_JS.replace("__MARKER__", json.dumps(marker)), timeout_sec=_ROW_WAIT_SECONDS)
    duration = state.get("duration")
    return RunRowView(title=str(state.get("title")), duration=duration if isinstance(duration, str) else None)
