"""What the private backend says of a chat's delegated workers: its subagent list and the log of its shells.

[INPUT]
- tests.support.chrome_mcp_e2e::get_e2e_api_url, http_json (POS: the private backend of the run)
- tests.support.chrome_skill_hooks_observe::backend_log_since (POS: what the backend logged after an offset)

[OUTPUT]
- subagent_rows(): the rows the server lists for a chat's subagents (what the page's snapshots carry)
- status_counts(): those rows counted by status
- worker_replies(): each worker's status, seconds and the start of its final reply
- shell_log(): the newest backend log lines about shells and their unit since an offset, for a step that did not end
- shell_log_lines(): the same filter over a log text, without a backend

[POS]
The delegation Chrome E2E reads these once the turn is over, and again when a claim fails: the workers of one run share its shell, so
a shell the backend closes ends the step of the worker that runs in it, and the worker still reports it done.
"""

from __future__ import annotations

import re
from collections import Counter

from tests.support.chrome_mcp_e2e import get_e2e_api_url, http_json
from tests.support.chrome_skill_hooks_observe import backend_log_since

# What the backend logs of the shells the workers run in, and of the unit that owns them: a shell is created, retired or closed
# (and why), and the chat's unit is built, replaced, or kept because subagents still run on it.
_SHELL_LOG_PATTERN = re.compile(
    r"Bash session|LocalExecutor|SIGTERM|terminated by|execution_cache_(?:created|replace|reuse)", re.IGNORECASE
)
SHELL_LOG_LINES = 20
_REPLY_CHARS = 100
_LOG_LINES_READ = 100_000


def subagent_rows(chat_id: str) -> list[dict[str, object]]:
    """What the server lists for the chat's subagents."""
    payload = http_json("GET", f"{get_e2e_api_url()}/api/v1/chats/{chat_id}/subagents")
    rows = payload.get("data") if isinstance(payload, dict) else None
    assert isinstance(rows, list), payload
    return [row for row in rows if isinstance(row, dict)]


def status_counts(rows: list[dict[str, object]]) -> dict[str, int]:
    return dict(Counter(str(row.get("status")) for row in rows))


def worker_replies(rows: list[dict[str, object]]) -> list[tuple[object, object, str]]:
    """Each listed worker's status, seconds and the start of its final reply: what a worker says of a shell step that did not end."""
    return [(row.get("status"), row.get("duration_seconds"), str(row.get("result"))[:_REPLY_CHARS]) for row in rows]


def shell_log_lines(log: str) -> list[str]:
    """The newest lines of ``log`` that tell of a shell or its unit: why one closed under a worker's step."""
    return [line for line in log.splitlines() if _SHELL_LOG_PATTERN.search(line)][-SHELL_LOG_LINES:]


def shell_log(log_offset: int) -> list[str]:
    """The newest backend log lines about shells and their unit since ``log_offset``."""
    return shell_log_lines(backend_log_since(get_e2e_api_url(), log_offset, limit=_LOG_LINES_READ))
