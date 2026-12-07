"""Chrome E2E: the Daily Review summary says when it was written at the viewer's clock (real model).

The summary route writes the summary of a day once, keeps it, and answers every later view from what it kept together with the
instant it was written. The store hands that instant back without a UTC offset, and the browser reads an instant without one as
the viewer's own clock, so a viewer east of UTC would be told a summary was written hours before it was. The check pins the
browser to a zone east of UTC whose clock is not UTC's at any hour, has the server write the summary of the viewer's today from a
chat made now with the real model, and opens the Daily Review, which asks for the summary and gets the kept one:
- the line under the summary card shows the viewer's clock for the instant the summary was written;
- the kept answer names the instant with its UTC offset, the same instant the write answered with.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pytest
from cdp_chat.support import wait_e2e_provider_ready

from tests.support.chrome_daily_review import chat_made_now, daily_review_tab, open_tab, viewer_clocks, wrap_footer
from tests.support.chrome_mcp_e2e import get_e2e_api_url, http_json, http_json_once, prepare_e2e_ui_session
from tests.support.e2e_provider_seed import seed_live_e2e_providers

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600)]

_EAST = "Asia/Shanghai"
# The model writes the summary within the route's own bound of a minute; the request waits past it.
_WRITE_TIMEOUT_SEC = 120.0


def _seed_model(api_url: str) -> None:
    """The real model route the summary is written on, seeded and answering."""
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider not ready; verify the .env.test LLM credentials")


def _summary_url(api_url: str, route: str, day: str) -> str:
    return f"{api_url}/api/v1/statistics/{route}?{urlencode({'date': day, 'timezone': _EAST})}"


def _write_summary(api_url: str, day: str) -> dict[str, object]:
    """The summary of ``day`` as the route answers the card's refresh button, which writes it anew."""
    status, body = http_json_once("POST", _summary_url(api_url, "daily-wrap/regenerate", day), timeout_sec=_WRITE_TIMEOUT_SEC)
    assert status == 200 and isinstance(body, dict), (status, body)
    data = body["data"]
    assert isinstance(data, dict) and data.get("summary"), f"the model wrote no summary: {data}"
    return data


# The summary is kept per day for the whole instance, so writing it is a global write.
@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="LIVE",
    private_reason="global_write_non_namespace",
)
@pytest.mark.e2e_search_policy("empty")
def test_daily_review_summary_says_when_it_was_written_at_the_viewers_clock_chrome_e2e() -> None:
    api_url = get_e2e_api_url()
    _seed_model(api_url)
    day = datetime.now(ZoneInfo(_EAST)).date().isoformat()

    with chat_made_now(api_url, f"E2E wrap clock {uuid.uuid4().hex[:8]}"):
        written = _write_summary(api_url, day)
        written_at = datetime.fromisoformat(str(written["generated_at"]))
        with daily_review_tab(_EAST) as (client, page):
            open_tab(client, page)
            footer = wrap_footer(client, page)
            [viewer_clock] = viewer_clocks(client, page, [written_at])
        kept = http_json("GET", _summary_url(api_url, "daily-wrap", day))

    assert footer.endswith(viewer_clock), {"footer": footer, "viewer_clock": viewer_clock, "written_at": written_at.isoformat()}
    assert isinstance(kept, dict) and isinstance(kept["data"], dict), kept
    kept_at = datetime.fromisoformat(str(kept["data"]["generated_at"]))
    assert kept["data"]["cached"] is True, kept
    assert kept_at.utcoffset() is not None and kept_at == written_at, {
        "kept": kept_at.isoformat(),
        "written": written_at.isoformat(),
    }
