"""The heartbeat half of the cron time-wire Chrome E2E: enables the heartbeat at a minute of its own, waits for its run, and
checks its last and next check on the viewer's clock.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: the real Chrome session, the zone pin, the loopback API helpers and the settings page opener)
- tests.support.cron_page_copy::heartbeat_messages (POS: the copy the heartbeat panel must show, so the test follows it)
- tests.support.cron_time_wire_probes::HEARTBEAT, HOST_PRELUDE, probe (POS: the page-side script that reads the panel)
- myrm_agent_harness.api::as_utc (POS: reads the server's UTC texts with the offset that names their instant)

[OUTPUT]
- Heartbeat: the last and next check as the status route sends them, texts that name UTC
- heartbeat_that_has_run: enables the heartbeat, yields once it has run, and disables it again on exit
- check_heartbeat_times_on_the_viewers_clock: pins the page to a zone and checks the panel's lines against the instants
- PAGE_TIMEOUT_SEC, epoch_ms: shared with the cron page checks of the same scenario

[POS]
Used by tests/e2e/test_cron_time_wire_chrome_e2e.py; split out so that file stays under its line budget.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from myrm_agent_harness.api import as_utc

from tests.support.chrome_mcp_e2e import (
    emulated_time_zone,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    open_settings_subroute,
    prepare_e2e_ui_session,
    reload_mcp_page,
    wait_for_state,
    warm_ui_route,
)
from tests.support.cron_page_copy import heartbeat_messages
from tests.support.cron_time_wire_probes import HEARTBEAT, HOST_PRELUDE, probe

# A cold dev server compiles the settings page on first use, and a host under load takes far longer than an idle one.
PAGE_TIMEOUT_SEC = 120.0
# The heartbeat fires at its booked slot, at most about three minutes after the enabling, and a run ends by its own 120 s
# timeout; the wait covers both on a loaded host. The slot is never a top-of-hour one, see heartbeat_that_has_run.
HEARTBEAT_RUN_TIMEOUT_SEC = 360.0


def epoch_ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


@dataclass(frozen=True)
class Heartbeat:
    """The heartbeat's last and next check as the status route sends them: texts that name UTC."""

    last_run_at: str
    next_run_at: str


def _next_heartbeat_run(api_url: str, previous_run_at: object, booked_slot: str) -> Heartbeat:
    """The heartbeat's checks once it has run after ``previous_run_at``, the last run of an earlier enabling if there was one.

    A run is recorded when it closes, so the wait covers the slot and the run. A timeout names the booked slot and the
    status the heartbeat was left in, which tells a run still in flight from a slot that was never dispatched.
    """
    deadline = time.monotonic() + HEARTBEAT_RUN_TIMEOUT_SEC
    status: object = None
    while time.monotonic() < deadline:
        status = http_json("GET", f"{api_url}/api/v1/cron/heartbeat/status")
        if isinstance(status, dict) and status.get("last_run_at") not in (None, previous_run_at):
            return Heartbeat(str(status["last_run_at"]), str(status["next_run_at"]))
        time.sleep(5.0)
    raise AssertionError(
        f"the heartbeat did not finish a run within {HEARTBEAT_RUN_TIMEOUT_SEC:.0f}s of its slot {booked_slot}: {status}"
    )


@contextmanager
def heartbeat_that_has_run(api_url: str) -> Iterator[Heartbeat]:
    """Enable the heartbeat to fire at a minute shortly ahead, wait until it has run, and disable it again on exit.

    There is one heartbeat per instance and enabling it replaces the user's settings, so a heartbeat that is already on is
    left alone: a Chrome E2E runs on an isolated runtime, where there is none. The run needs no model to be recorded.
    """
    before = http_json("GET", f"{api_url}/api/v1/cron/heartbeat/status")
    assert isinstance(before, dict) and before.get("enabled") is False, f"the heartbeat is in use, so it is left alone: {before}"
    # Two minutes ahead, so the booked slot is still in the future when the enabling reaches the server. Minute 0 is avoided:
    # a top-of-hour cron takes the scheduler's random stagger of up to five minutes, which this test does not measure.
    minute = (datetime.now(UTC) + timedelta(minutes=2)).minute or 1
    schedule: dict[str, object] = {"schedule_kind": "cron", "cron_expr": f"{minute} * * * *", "timezone": "UTC"}
    # The heartbeat is switched off on every exit from here on, so a failed check cannot leave it on for the next run.
    try:
        enabled = http_json("POST", f"{api_url}/api/v1/cron/heartbeat/enable", schedule)
        assert isinstance(enabled, dict) and enabled.get("cron_expr") == f"{minute} * * * *", enabled
        booked_slot = enabled.get("next_run_at")
        assert isinstance(booked_slot, str) and as_utc(datetime.fromisoformat(booked_slot)).minute == minute, enabled
        yield _next_heartbeat_run(api_url, before.get("last_run_at"), booked_slot)
    finally:
        http_json("POST", f"{api_url}/api/v1/cron/heartbeat/disable")


def check_heartbeat_times_on_the_viewers_clock(time_zone: str, beat: Heartbeat) -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    warm_ui_route("/settings/cron")
    page_url = f"{get_e2e_ui_url().rstrip('/')}/settings/cron"
    with open_settings_subroute("/settings/cron", timeout_ms=90_000) as (client, page):
        with emulated_time_zone(client, page, time_zone):
            reload_mcp_page(client, page, target_url=page_url, timeout_ms=90_000)
            # The labels belong to the page's language, which the page itself reports, so both are handed to it.
            labels = {
                locale: {"last": heartbeat_messages(locale)["lastRun"], "next": heartbeat_messages(locale)["nextRun"]}
                for locale in ("en", "zh")
            }
            spec = {
                "labels": labels,
                "lastMs": epoch_ms(as_utc(datetime.fromisoformat(beat.last_run_at))),
                "nextMs": epoch_ms(as_utc(datetime.fromisoformat(beat.next_run_at))),
                "nextText": beat.next_run_at,
            }
            shown = wait_for_state(
                client, page, probe(HOST_PRELUDE, HEARTBEAT, spec=spec), timeout_sec=PAGE_TIMEOUT_SEC, page_url=page_url
            )
            assert shown["zone"] == time_zone, shown
            # The last check is followed by the result of the run in the same line.
            assert str(shown["last"]).startswith(str(shown["expectedLast"])), shown
            assert shown["next"] == shown["expectedNext"], shown
            # The viewer's clock must differ from the one a misread server text gives, or a misreading panel would pass.
            assert shown["expectedNext"] != shown["misreadNext"], shown
