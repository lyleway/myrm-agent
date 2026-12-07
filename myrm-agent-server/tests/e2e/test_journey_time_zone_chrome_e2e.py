"""Chrome E2E: the Journey page's Daily Review asks for a day in the viewer's time zone (no LLM).

``/statistics/daily-journal`` buckets one calendar day in the zone its ``timezone`` query names and falls back to UTC
without it, so a viewer east or west of UTC would read another day's journal. Each check pins the browser's time zone,
opens the Daily Review tab, and reads the requests the page really makes and the answers the server gives:
- the day the tab opens on is the viewer's today;
- picking another day asks for exactly that day;
- every request names the viewer's zone, and the server answers each one with that day in that zone.
"""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from chrome_mcp.client import ChromeMcpClient, McpPage

from tests.support.chrome_mcp_e2e import (
    chat_search,
    dismiss_blocking_modals,
    emulated_time_zone,
    get_e2e_api_url,
    get_e2e_ui_url,
    navigate_mcp_page,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600)]

_EAST = "Asia/Shanghai"
_WEST = "America/Los_Angeles"
_PICKED_DAY = "2026-03-11"

_DAILY_REVIEW_TAB = """Array.from(document.querySelectorAll('[role="tab"]'))
    .find((el) => /Daily Review|每日回顾/.test(el.textContent || ''))"""

_TAB_PRESENT_JS = f"(() => ({{ ready: !!({_DAILY_REVIEW_TAB}) }}))()"

# Selecting the tab mounts the journal; the date input is there once it has. Radix tabs activate on pointerdown, so a bare
# click() would not select it.
_OPEN_DAILY_REVIEW_JS = f"""(() => {{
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

# The journal calls the page makes from now on: the day and the zone each one names, then the status and the day and zone
# the server answers with (null until it has answered).
_CAPTURE_JOURNAL_CALLS_JS = """(() => {
  if (window.__e2eJournalCalls) return { hooked: true };
  window.__e2eJournalCalls = [];
  const original = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const href = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const pending = original(input, init);
    if (href.includes('/statistics/daily-journal')) {
      const url = new URL(href, location.href);
      const call = {
        date: url.searchParams.get('date'),
        timezone: url.searchParams.get('timezone'),
        status: null,
        answered: null,
      };
      window.__e2eJournalCalls.push(call);
      pending
        .then(async (response) => {
          const body = await response.clone().json().catch(() => null);
          call.answered = body && body.data ? { date: body.data.date, timezone: body.data.timezone } : null;
          call.status = response.status;
        })
        .catch(() => { call.status = 0; });
    }
    return pending;
  };
  return { hooked: true };
})()"""

_JOURNAL_CALLS_JS = """(() => {
  const calls = window.__e2eJournalCalls || [];
  return {
    ready: calls.some((call) => __WANTED__) && calls.every((call) => call.status !== null),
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


def _journal_calls(client: ChromeMcpClient, page: McpPage, day: str | None) -> dict[str, object]:
    """Wait until the page has asked for ``day`` (any day when ``None``) and every call has been answered; returns them all."""
    wanted = "true" if day is None else f"call.date === {json.dumps(day)}"
    return wait_for_state(client, page, _JOURNAL_CALLS_JS.replace("__WANTED__", wanted), timeout_sec=60.0)


def _check_daily_review_requests(zone: str) -> None:
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)
    warm_ui_route("/journey")
    zone_info = ZoneInfo(zone)

    with open_mcp_page(f"{ui_url}/") as (client, page):
        chat_search.wait_for_chat_home(client, page)
        with emulated_time_zone(client, page, zone):
            journey_url = f"{ui_url}/journey"
            navigate_mcp_page(client, page, journey_url)
            dismiss_blocking_modals(client, page)
            wait_for_state(client, page, _TAB_PRESENT_JS, timeout_sec=90.0, page_url=journey_url)
            client.evaluate(page, _CAPTURE_JOURNAL_CALLS_JS, timeout_sec=15.0)

            # The clock is read on both sides of the first request, so a midnight in the viewer's zone cannot fail the check.
            todays = {datetime.now(zone_info).date().isoformat()}
            wait_for_state(client, page, _OPEN_DAILY_REVIEW_JS, timeout_sec=60.0)
            opened = _journal_calls(client, page, None)
            todays.add(datetime.now(zone_info).date().isoformat())

            picked = chat_search.evaluate_dict(client, page, _PICK_DAY_JS.replace("__DAY__", json.dumps(_PICKED_DAY)))
            assert picked.get("ok") is True, picked
            settled = _journal_calls(client, page, _PICKED_DAY)

    assert opened["zone"] == zone, opened
    calls = settled["calls"]
    assert isinstance(calls, list)
    assert calls[0]["date"] in todays, {"calls": calls, "viewer_todays": sorted(todays)}
    assert {call["timezone"] for call in calls} == {zone}, calls
    assert {call["status"] for call in calls} == {200}, calls
    assert all(call["answered"] == {"date": call["date"], "timezone": zone} for call in calls), calls


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_daily_review_requests_name_viewer_zone_east_of_utc_chrome_e2e() -> None:
    _check_daily_review_requests(_EAST)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_daily_review_requests_name_viewer_zone_west_of_utc_chrome_e2e() -> None:
    _check_daily_review_requests(_WEST)
