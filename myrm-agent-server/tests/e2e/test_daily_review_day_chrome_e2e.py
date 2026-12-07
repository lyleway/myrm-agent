"""Chrome E2E: a chat made now is on the Daily Review of the viewer's today, at the viewer's clock (no LLM).

The journal counts a chat on the day its creation time falls on in the zone the request names, and prints the time it was made
at. For a viewer far east of UTC the date is a day ahead of UTC's in the second half of the UTC day, for a viewer far west a day
behind it in the first half, and a day counted in UTC would not hold the chat made a minute ago. Each check pins the browser to a
zone, makes a chat through the API and opens the Daily Review on the viewer's today:
- the chat is on that day's timeline, at the clock the viewer's zone reads for the moment it was made;
- the tab asked the journal and the summary for the viewer's date, in the viewer's zone.
One check takes the zone whose date is not UTC's right now, the other a zone east of UTC whose clock is not UTC's at any hour.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.support.chrome_daily_review import daily_review_tab, open_tab, recorded_calls
from tests.support.chrome_mcp_e2e import chat_search, get_e2e_api_url, http_json, wait_for_state

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600)]

# Neither zone observes daylight saving: UTC+14's date is ahead of UTC's from 10:00 UTC to midnight, UTC-11's is behind it from
# midnight to 11:00 UTC, so one of the two always reads another date than UTC does.
_FAR_EAST = "Pacific/Kiritimati"
_FAR_WEST = "Pacific/Pago_Pago"
_EAST = "Asia/Shanghai"

# The timeline row of the chat: the clock printed in front of its title.
_TIMELINE_ENTRY_JS = """(() => {
  const entries = Array.from(document.querySelectorAll('p.truncate')).map((el) => ({
    title: (el.textContent || '').trim(),
    clock: (el.closest('div.flex')?.querySelector('span.tabular-nums')?.textContent || '').trim(),
  }));
  const found = entries.find((entry) => entry.title === __TITLE__);
  return { ready: !!found, clock: found ? found.clock : null, titles: entries.map((entry) => entry.title).slice(0, 40) };
})()"""

# How the page writes an instant on the timeline: its own locale, in the pinned zone.
_RENDERED_CLOCKS_JS = """(() => ({
  clocks: __INSTANTS__.map((iso) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })),
}))()"""

# The server stamps the chat with its own clock, which is this test's clock; the slack covers the stamp's rounding.
_STAMP_SLACK = timedelta(seconds=2)


def _zone_off_utc_date() -> str:
    """A zone whose calendar date is not UTC's at this moment."""
    return _FAR_EAST if datetime.now(UTC).hour >= 10 else _FAR_WEST


@contextmanager
def _chat_made_now(api_url: str, title: str) -> Iterator[None]:
    """A chat the server stamps with its own clock; deleted on the way out."""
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


def _check_new_chat_on_viewers_today(zone: str, *, date_differs_from_utc: bool) -> None:
    zone_info = ZoneInfo(zone)
    title = f"E2E journal day {uuid.uuid4().hex[:8]}"

    with daily_review_tab(zone) as (client, page):
        utc_today = datetime.now(UTC).date().isoformat()
        viewer_today = datetime.now(zone_info).date().isoformat()
        if date_differs_from_utc:
            assert viewer_today != utc_today, (
                f"{zone} reads UTC's date {utc_today}: the check cannot tell a UTC day from the viewer's"
            )
        # The chat is made once the session is prepared and before the tab is opened, so the first journal request already holds it.
        made_from = datetime.now(UTC) - _STAMP_SLACK
        with _chat_made_now(get_e2e_api_url(), title):
            made_to = datetime.now(UTC) + _STAMP_SLACK
            open_tab(client, page)
            calls = recorded_calls(client, page)["calls"]
            timeline = wait_for_state(client, page, _TIMELINE_ENTRY_JS.replace("__TITLE__", json.dumps(title)), timeout_sec=60.0)
        instants = json.dumps([made_from.isoformat(), made_to.isoformat()])
        viewer_clocks = chat_search.evaluate_dict(client, page, _RENDERED_CLOCKS_JS.replace("__INSTANTS__", instants))["clocks"]

    assert isinstance(calls, list)
    journal = [call for call in calls if call["route"] == "journal"]
    wrap = [call for call in calls if call["route"] == "wrap"]
    assert {call["date"] for call in journal} == {viewer_today}, {"calls": calls, "viewer_today": viewer_today}
    assert {call["timezone"] for call in journal} == {zone}, calls
    assert {call["date"] for call in wrap} == {viewer_today}, calls
    assert {call["timezone"] for call in wrap} == {zone}, calls
    assert title in timeline["titles"], timeline
    assert timeline["clock"] in viewer_clocks, {"timeline_clock": timeline["clock"], "viewer_clocks": viewer_clocks, "zone": zone}


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_daily_review_lists_a_new_chat_where_the_viewers_date_is_not_utcs_chrome_e2e() -> None:
    _check_new_chat_on_viewers_today(_zone_off_utc_date(), date_differs_from_utc=True)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_daily_review_lists_a_new_chat_at_the_clock_of_a_viewer_east_of_utc_chrome_e2e() -> None:
    _check_new_chat_on_viewers_today(_EAST, date_differs_from_utc=False)
