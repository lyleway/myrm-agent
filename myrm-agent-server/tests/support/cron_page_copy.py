"""The copy the cron pages and the chat's task cards show, read from the locale files the pages render from.

[INPUT]
- myrm-agent-frontend/locales/{en,zh}.json::cron, heartbeat, common.relativeDate (POS: the messages of the cron pages, the task
  cards, the heartbeat panel and the relative times next to a job's last run)

[OUTPUT]
- cron_messages(locale): the ``cron`` messages of one language
- heartbeat_messages(locale): the ``heartbeat`` messages of one language (the panel's "Last check" / "Next check" labels, ...)
- relative_time_messages(locale): the ``common.relativeDate`` messages of one language ("Just now", "{count}m ago", ...)
- All three let a Chrome E2E check the page against the copy it ships and not against a restated sentence that would drift from it

[POS]
Used by the cron Chrome E2E tests (tests/e2e/test_cron_time_wire_chrome_e2e.py, tests/e2e/test_cron_manage_tool_live_chrome_e2e.py,
tests/e2e/test_cron_manage_tool_live_flows_chrome_e2e.py).
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

_LOCALES_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "locales"


@cache
def _locale(locale: str) -> dict[str, object]:
    document: dict[str, object] = json.loads((_LOCALES_DIR / f"{locale}.json").read_text(encoding="utf-8"))
    return document


def _messages_at(locale: str, *path: str) -> dict[str, str]:
    """The text messages under ``path`` in the locale file; a missing branch fails the test with its name."""
    node: object = _locale(locale)
    for key in path:
        assert isinstance(node, dict) and key in node, f"{locale}.json has no {'.'.join(path)} messages"
        node = node[key]
    assert isinstance(node, dict), f"{locale}.json: {'.'.join(path)} is not a message group"
    return {key: value for key, value in node.items() if isinstance(value, str)}


def cron_messages(locale: str) -> dict[str, str]:
    """The ``cron`` messages of ``locale`` (``en`` or ``zh``)."""
    return _messages_at(locale, "cron")


def heartbeat_messages(locale: str) -> dict[str, str]:
    """The ``heartbeat`` messages of ``locale``."""
    return _messages_at(locale, "heartbeat")


def relative_time_messages(locale: str) -> dict[str, str]:
    """The ``common.relativeDate`` messages of ``locale``."""
    return _messages_at(locale, "common", "relativeDate")
