"""Chrome E2E: the Journey page's Daily Review asks for a day in the viewer's time zone (no LLM).

The tab asks two routes about one day, ``/statistics/daily-journal`` and ``/statistics/daily-wrap``. Both bucket one calendar
day in the zone their ``timezone`` query names and fall back to UTC without it, so a viewer east or west of UTC would read
another day's journal and another day's summary. Each check pins the browser's time zone, opens the Daily Review tab, and reads
the requests the page really makes and the answers the journal gives:
- the day the tab opens on is the viewer's today;
- picking another day asks for exactly that day;
- both routes are asked for the same days in the viewer's zone, and the journal answers each day in that zone.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from tests.support.chrome_daily_review import daily_review_tab, open_tab, pick_day, recorded_calls

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600)]

_EAST = "Asia/Shanghai"
_WEST = "America/Los_Angeles"
_PICKED_DAY = "2026-03-11"


def _check_daily_review_requests(zone: str) -> None:
    zone_info = ZoneInfo(zone)

    with daily_review_tab(zone) as (client, page):
        # The clock is read on both sides of the first request, so a midnight in the viewer's zone cannot fail the check.
        todays = {datetime.now(zone_info).date().isoformat()}
        open_tab(client, page)
        opened = recorded_calls(client, page)
        todays.add(datetime.now(zone_info).date().isoformat())

        pick_day(client, page, _PICKED_DAY)
        settled = recorded_calls(client, page, _PICKED_DAY)

    assert opened["zone"] == zone, opened
    calls = settled["calls"]
    assert isinstance(calls, list)
    journal = [call for call in calls if call["route"] == "journal"]
    wrap = [call for call in calls if call["route"] == "wrap"]
    assert journal[0]["date"] in todays, {"calls": calls, "viewer_todays": sorted(todays)}
    assert {call["timezone"] for call in journal} == {zone}, calls
    assert {call["status"] for call in journal} == {200}, calls
    assert all(call["answered"] == {"date": call["date"], "timezone": zone} for call in journal), calls
    assert {call["date"] for call in wrap} == {call["date"] for call in journal}, calls
    assert {call["timezone"] for call in wrap} == {zone}, calls


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_daily_review_requests_name_viewer_zone_east_of_utc_chrome_e2e() -> None:
    _check_daily_review_requests(_EAST)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
def test_daily_review_requests_name_viewer_zone_west_of_utc_chrome_e2e() -> None:
    _check_daily_review_requests(_WEST)
