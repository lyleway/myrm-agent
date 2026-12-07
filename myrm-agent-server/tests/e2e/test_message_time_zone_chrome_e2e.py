"""Chrome E2E: chat message times follow the viewer's time zone, from the stored row to the exported file (no LLM).

A chat is created through the API with a user and an assistant message stamped one second apart, each written with the
viewer's own UTC offset, and each check pins the browser's time zone, so a check holds or fails with the stack, not with
the zone of the host that runs it. The instant falls on a different calendar day in UTC than in the east and west zones, so
a render that dropped the offset shows the wrong day as well as the wrong clock:
- the messages API hands the client each instant as UTC with an explicit offset, whatever offset it was written with;
- the label under each message and its tooltip show the viewer's day and clock;
- the Markdown and HTML exports stamp each message with the viewer's time.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from chrome_mcp.client import ChromeMcpClient, McpPage

from tests.support.chrome_mcp_e2e import (
    chat_search,
    dismiss_blocking_modals,
    emulated_time_zone,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    navigate_mcp_page,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600)]

_EAST = "Asia/Shanghai"
_WEST = "America/Los_Angeles"
_UTC = "UTC"

# The user message's wall clock in the viewer's own zone (year, month, day, hour, minute): its UTC reading is the previous
# day (east), the next day (west) or the same one (UTC).
_WALL_CLOCK = {_EAST: (2026, 3, 11, 4, 30), _WEST: (2026, 3, 9, 20, 30), _UTC: (2026, 3, 10, 20, 30)}
_ROLES = ("user", "assistant")

# What the page shows for one message: the label under it and its tooltip.
_SHOWN_JS = """(() => {
  const labels = Array.from(document.querySelectorAll('span.select-none[title]'))
    .filter((el) => el.className.includes('text-muted-foreground/60'));
  return {
    ready: labels.length >= 2,
    zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    shown: labels.map((el) => ({ label: (el.textContent || '').trim(), title: el.getAttribute('title') || '' })),
  };
})()"""

# How the browser itself writes the instant: the label tiers and the tooltip of the message timestamp (the app speaks zh
# and en), and what Date.toLocaleString gives the exports.
_EXPECTED_JS = """(() => {
  const instant = new Date(__INSTANT__);
  const clock = { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' };
  const tiers = [
    clock,
    { month: 'short', day: 'numeric', ...clock },
    { year: 'numeric', month: 'short', day: 'numeric', ...clock },
  ];
  const tooltip = {
    weekday: 'long', year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
  };
  const locales = ['zh', 'en'];
  return {
    labels: locales.flatMap((locale) => tiers.map((tier) => new Intl.DateTimeFormat(locale, tier).format(instant))),
    titles: locales.map((locale) => new Intl.DateTimeFormat(locale, tooltip).format(instant)),
    exported: instant.toLocaleString(),
  };
})()"""

# A download is captured as its Blob and never reaches the browser's download folder.
_CAPTURE_DOWNLOADS_JS = """(() => {
  if (window.__e2eDownloads) return { hooked: true };
  window.__e2eDownloads = [];
  const createObjectURL = URL.createObjectURL.bind(URL);
  URL.createObjectURL = (blob) => {
    if (blob instanceof Blob) window.__e2eDownloads.push(blob);
    return createObjectURL(blob);
  };
  const click = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () {
    if (this.download && this.href.startsWith('blob:')) return undefined;
    return click.call(this);
  };
  return { hooked: true };
})()"""

_NO_DIALOG_JS = """(() => ({ ready: !document.querySelector('[role="dialog"]') }))()"""

_OPEN_EXPORT_DIALOG_JS = """(() => {
  if (document.querySelector('[role="dialog"]')) return { ready: true };
  const opener = Array.from(document.querySelectorAll('button[title]'))
    .find((el) => /Export session|导出会话/.test(el.getAttribute('title') || ''));
  if (opener) opener.click();
  return { ready: false, opener: !!opener };
})()"""

_PICK_FORMAT_JS = """(() => {
  const dialog = document.querySelector('[role="dialog"]');
  const card = dialog && Array.from(dialog.querySelectorAll('button'))
    .find((el) => (el.querySelector('span')?.textContent || '').trim() === __FORMAT__);
  if (!card) return { ready: false };
  card.click();
  return { ready: /(^|\\s)border-primary(\\s|$)/.test(card.className) };
})()"""

_DOWNLOAD_JS = """(() => {
  const dialog = document.querySelector('[role="dialog"]');
  const action = dialog && Array.from(dialog.querySelectorAll('button'))
    .find((el) => /Download Selected Format|下载所选格式/.test(el.textContent || ''));
  if (!action || action.disabled) return { ok: false };
  action.click();
  return { ok: true };
})()"""


def _wall_clock(zone: str) -> datetime:
    year, month, day, hour, minute = _WALL_CLOCK[zone]
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(zone))


@contextmanager
def _seeded_chat(api_url: str, first_message_at: datetime) -> Iterator[tuple[str, list[datetime]]]:
    """A chat with a user and an assistant message one second apart, each written with its datetime's own offset.

    Yields the chat id and the two moments in the viewer's zone, in message order; the chat is deleted on the way out.
    """
    chat_id = f"e2etime{uuid.uuid4().hex[:8]}"
    moments = [first_message_at, first_message_at + timedelta(seconds=1)]
    http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        {
            "chat_id": chat_id,
            "title": "E2E message times",
            "action_mode": "agent",
            "is_incognito": False,
            "messages": [
                {
                    "messageId": f"msg-{role}-{uuid.uuid4().hex[:8]}",
                    "chatId": chat_id,
                    "role": role,
                    "content": f"E2E {role} message",
                    "createdAt": moment.isoformat(),
                }
                for role, moment in zip(_ROLES, moments, strict=True)
            ],
        },
    )
    try:
        yield chat_id, moments
    finally:
        http_json("DELETE", f"{api_url}/api/v1/chats/{chat_id}", expected_statuses=frozenset({200, 204, 404}))


def _assert_messages_carry_utc_offset(api_url: str, chat_id: str, moments: list[datetime]) -> None:
    """The client gets each moment as UTC with an explicit offset, whatever offset it was written with."""
    body = http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/messages")
    assert isinstance(body, dict)
    data = body["data"]
    assert isinstance(data, dict)
    created = [str(message["createdAt"]) for message in data["messages"]]
    assert len(created) == len(moments), created
    for value, moment in zip(created, moments, strict=True):
        assert value.endswith(("Z", "+00:00")), value
        assert datetime.fromisoformat(value) == moment, {"api": value, "written": moment.isoformat()}


def _expected_renderings(client: ChromeMcpClient, page: McpPage, instant: datetime) -> dict[str, object]:
    return chat_search.evaluate_dict(client, page, _EXPECTED_JS.replace("__INSTANT__", json.dumps(instant.isoformat())))


def _open_chat(client: ChromeMcpClient, page: McpPage, chat_id: str, zone: str) -> dict[str, object]:
    """Load the chat in the pinned zone and wait until both message labels are on the page."""
    chat_url = f"{get_e2e_ui_url()}/{chat_id}"
    navigate_mcp_page(client, page, chat_url)
    dismiss_blocking_modals(client, page)
    state = wait_for_state(client, page, _SHOWN_JS, timeout_sec=90.0, page_url=chat_url)
    assert state["zone"] == zone, state
    return state


def _export_text(client: ChromeMcpClient, page: McpPage, export_format: str, captured_before: int) -> str:
    """Download the chat in ``export_format`` through the export dialog; returns the file's text."""
    wait_for_state(client, page, _NO_DIALOG_JS, timeout_sec=30.0)
    wait_for_state(client, page, _OPEN_EXPORT_DIALOG_JS, timeout_sec=30.0)
    wait_for_state(client, page, _PICK_FORMAT_JS.replace("__FORMAT__", json.dumps(export_format)), timeout_sec=30.0)
    assert chat_search.evaluate_dict(client, page, _DOWNLOAD_JS).get("ok") is True
    wait_for_state(
        client,
        page,
        f"(() => ({{ ready: (window.__e2eDownloads || []).length > {captured_before} }}))()",
        timeout_sec=60.0,
    )
    file = client.evaluate(
        page,
        f"(async () => ({{ text: await window.__e2eDownloads[{captured_before}].text() }}))()",
        timeout_sec=30.0,
    )
    assert isinstance(file, dict), file
    return str(file["text"])


def _check_message_labels(zone: str) -> None:
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)

    with _seeded_chat(api_url, _wall_clock(zone)) as (chat_id, moments):
        _assert_messages_carry_utc_offset(api_url, chat_id, moments)
        warm_ui_route(f"/{chat_id}")
        with open_mcp_page(f"{ui_url}/") as (client, page):
            chat_search.wait_for_chat_home(client, page)
            with emulated_time_zone(client, page, zone):
                state = _open_chat(client, page, chat_id, zone)
                expected = [_expected_renderings(client, page, moment) for moment in moments]

    shown = state["shown"]
    assert isinstance(shown, list) and len(shown) == len(moments), state
    for item, moment, renderings in zip(shown, moments, expected, strict=True):
        assert isinstance(item, dict)
        label, title = str(item["label"]), str(item["title"])
        utc_clock = moment.astimezone(UTC).strftime("%H:%M")
        assert label in renderings["labels"], {"label": label, "expected": renderings["labels"]}
        assert title in renderings["titles"], {"title": title, "expected": renderings["titles"]}
        assert moment.strftime("%H:%M") in label, {"label": label, "viewer_clock": moment.strftime("%H:%M")}
        assert re.search(rf"(?<!\d){moment.day}(?!\d)", label), {"label": label, "viewer_day": moment.day}
        if zone != _UTC:
            assert utc_clock not in label, {"label": label, "utc_clock": utc_clock}


def _check_exports(zone: str) -> None:
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)

    with _seeded_chat(api_url, _wall_clock(zone)) as (chat_id, moments):
        warm_ui_route(f"/{chat_id}")
        with open_mcp_page(f"{ui_url}/") as (client, page):
            chat_search.wait_for_chat_home(client, page)
            with emulated_time_zone(client, page, zone):
                _open_chat(client, page, chat_id, zone)
                exported = [str(_expected_renderings(client, page, moment)["exported"]) for moment in moments]
                client.evaluate(page, _CAPTURE_DOWNLOADS_JS, timeout_sec=15.0)
                markdown = _export_text(client, page, "Markdown", 0)
                html = _export_text(client, page, "HTML", 1)

    for role, stamp in zip(_ROLES, exported, strict=True):
        assert f"**{role.capitalize()}** · {stamp}" in markdown, {"role": role, "expected": stamp, "markdown": markdown[:600]}
        assert stamp in html, {"role": role, "expected": stamp}


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_message_labels_follow_viewer_zone_east_of_utc_chrome_e2e() -> None:
    _check_message_labels(_EAST)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_message_labels_follow_viewer_zone_west_of_utc_chrome_e2e() -> None:
    _check_message_labels(_WEST)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_message_labels_follow_viewer_zone_at_utc_chrome_e2e() -> None:
    _check_message_labels(_UTC)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_exported_times_follow_viewer_zone_east_of_utc_chrome_e2e() -> None:
    _check_exports(_EAST)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_exported_times_follow_viewer_zone_west_of_utc_chrome_e2e() -> None:
    _check_exports(_WEST)
