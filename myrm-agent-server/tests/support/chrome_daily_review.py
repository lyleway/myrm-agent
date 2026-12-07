"""The Journey page's Daily Review tab in a page pinned to a time zone, with what the tab asks the server recorded.

The tab asks two routes about one day, ``/statistics/daily-journal`` (the timeline and the counts) and ``/statistics/daily-wrap``
(the written summary), and both bucket that day in the zone the request names and in UTC without one. A page that pins its
zone and records both calls shows which day each route was asked for and in which zone.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: Shared real-Chrome MCP helpers for formal UI E2E tests)

[OUTPUT]
- daily_review_tab(): a page in the given zone on the Journey route, the Daily Review tab present and the call recorder installed
- open_tab() / pick_day(): select the Daily Review tab, set its date input
- recorded_calls(): waits until the tab has asked both routes about a day and the journal has answered every call, and returns the calls
- chat_made_now(): a chat the server stamps with its own clock, so it falls on the viewer's today
- viewer_clocks(): the clock the page writes for each instant, in its locale and pinned zone
- wrap_footer(): the text under the summary card, which says when the summary was written

[POS]
Page side and driver of the Daily Review Chrome E2E nodes: each node declares the zone and what the tab must show or ask for.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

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

_DAILY_REVIEW_TAB = """Array.from(document.querySelectorAll('[role="tab"]'))
    .find((el) => /Daily Review|每日回顾/.test(el.textContent || ''))"""

_TAB_PRESENT_JS = f"(() => ({{ ready: !!({_DAILY_REVIEW_TAB}) }}))()"

# Selecting the tab mounts the journal; the date input is there once it has. Radix tabs activate on pointerdown, so a bare
# click() would not select it.
_OPEN_TAB_JS = f"""(() => {{
  const tab = {_DAILY_REVIEW_TAB};
  if (tab && tab.getAttribute('aria-selected') !== 'true') {{
    const opts = {{ bubbles: true, cancelable: true, composed: true, button: 0, detail: 1, view: window }};
    tab.dispatchEvent(new PointerEvent('pointerdown', {{ ...opts, pointerId: 1, isPrimary: true }}));
    tab.dispatchEvent(new MouseEvent('mousedown', opts));
    tab.dispatchEvent(new MouseEvent('mouseup', opts));
    tab.dispatchEvent(new MouseEvent('click', opts));
  }}
  return {{ ready: !!document.querySelector('input[type="date"]') }};
}})()"""

# The calls to the two routes the page makes from now on: which route, the day and the zone each names, then the status and the
# day and zone the server answers with (null until it has answered, and null for an answer that is not a success). The wrap route
# can take up to a minute to answer when it writes the summary, so nothing waits for it.
_RECORD_CALLS_JS = """(() => {
  if (window.__e2eDailyReviewCalls) return { hooked: true };
  window.__e2eDailyReviewCalls = [];
  const original = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const href = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const pending = original(input, init);
    const route = /\\/statistics\\/daily-(journal|wrap)(\\?|$)/.exec(href);
    if (route) {
      const url = new URL(href, location.href);
      const call = {
        route: route[1],
        date: url.searchParams.get('date'),
        timezone: url.searchParams.get('timezone'),
        status: null,
        answered: null,
      };
      window.__e2eDailyReviewCalls.push(call);
      pending
        .then(async (response) => {
          const body = await response.clone().json().catch(() => null);
          call.answered = body && body.data ? { date: body.data.date, timezone: body.data.timezone ?? null } : null;
          call.status = response.status;
        })
        .catch(() => { call.status = 0; });
    }
    return pending;
  };
  return { hooked: true };
})()"""

_RECORDED_CALLS_JS = """(() => {
  const calls = window.__e2eDailyReviewCalls || [];
  const wanted = __DAY__;
  const asked = (route) => calls.some((call) => call.route === route && (wanted === null || call.date === wanted));
  return {
    ready: asked('journal') && asked('wrap')
      && calls.every((call) => call.route !== 'journal' || call.status !== null),
    zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    calls,
  };
})()"""

# React reads a controlled input through its native value setter plus an input event.
_PICK_DAY_JS = """(() => {
  const input = document.querySelector('input[type="date"]');
  if (!input) return { ok: false };
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, __DAY__);
  input.dispatchEvent(new Event('input', { bubbles: true }));
  return { ok: true };
})()"""

# How the page writes an instant on the Daily Review: its own locale, in the pinned zone.
_RENDERED_CLOCKS_JS = """(() => ({
  clocks: __INSTANTS__.map((iso) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })),
}))()"""

# The line under the summary card, which says when the summary was written.
_WRAP_FOOTER_JS = """(() => {
  const footer = Array.from(document.querySelectorAll('p')).find(
    (el) => el.className.includes('text-right') && el.className.includes('text-[10px]'),
  );
  return { ready: !!footer, text: footer ? (footer.textContent || '').trim() : null };
})()"""


@contextmanager
def daily_review_tab(zone: str) -> Iterator[tuple[ChromeMcpClient, McpPage]]:
    """A page in ``zone`` on the Journey route, the Daily Review tab present but not yet selected, its calls recorded from now on."""
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(get_e2e_api_url())
    warm_ui_route("/journey")
    with open_mcp_page(f"{ui_url}/") as (client, page):
        chat_search.wait_for_chat_home(client, page)
        with emulated_time_zone(client, page, zone):
            journey_url = f"{ui_url}/journey"
            navigate_mcp_page(client, page, journey_url)
            dismiss_blocking_modals(client, page)
            wait_for_state(client, page, _TAB_PRESENT_JS, timeout_sec=90.0, page_url=journey_url)
            client.evaluate(page, _RECORD_CALLS_JS, timeout_sec=15.0)
            yield client, page


def open_tab(client: ChromeMcpClient, page: McpPage) -> None:
    """Select the Daily Review tab; returns once its date input is on the page."""
    wait_for_state(client, page, _OPEN_TAB_JS, timeout_sec=60.0)


def pick_day(client: ChromeMcpClient, page: McpPage, day: str) -> None:
    """Set the tab's date input to ``day`` (YYYY-MM-DD) as a user's pick does."""
    picked = chat_search.evaluate_dict(client, page, _PICK_DAY_JS.replace("__DAY__", json.dumps(day)))
    assert picked.get("ok") is True, picked


def recorded_calls(client: ChromeMcpClient, page: McpPage, day: str | None = None) -> dict[str, object]:
    """Wait until both routes were asked about ``day`` (any day when ``None``) and the journal answered every call; returns all calls."""
    wanted = "null" if day is None else json.dumps(day)
    return wait_for_state(client, page, _RECORDED_CALLS_JS.replace("__DAY__", wanted), timeout_sec=60.0)


@contextmanager
def chat_made_now(api_url: str, title: str) -> Iterator[None]:
    """A chat the server stamps with its own clock, so it falls on the viewer's today; deleted on the way out."""
    chat_id = f"e2eday{uuid.uuid4().hex[:8]}"
    http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        {
            "chat_id": chat_id,
            "title": title,
            "action_mode": "agent",
            "is_incognito": False,
            "messages": [
                {"messageId": f"msg-{uuid.uuid4().hex[:8]}", "chatId": chat_id, "role": "user", "content": "E2E journal day"}
            ],
        },
    )
    try:
        yield
    finally:
        http_json("DELETE", f"{api_url}/api/v1/chats/{chat_id}", expected_statuses=frozenset({200, 204, 404}))


def viewer_clocks(client: ChromeMcpClient, page: McpPage, instants: list[datetime]) -> list[str]:
    """The clock the page writes for each of ``instants``, in its locale and the zone it is pinned to."""
    script = _RENDERED_CLOCKS_JS.replace("__INSTANTS__", json.dumps([instant.isoformat() for instant in instants]))
    clocks = chat_search.evaluate_dict(client, page, script)["clocks"]
    assert isinstance(clocks, list), clocks
    return [str(clock) for clock in clocks]


def wrap_footer(client: ChromeMcpClient, page: McpPage) -> str:
    """The text under the summary card once the card is on the page."""
    footer = wait_for_state(client, page, _WRAP_FOOTER_JS, timeout_sec=90.0)
    return str(footer["text"])
