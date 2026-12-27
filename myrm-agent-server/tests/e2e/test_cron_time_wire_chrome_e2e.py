"""Chrome E2E: the cron page shows the server's UTC job times on the viewer's clock, saves the expiry the viewer types as the
instant it names, and refuses an expiry that has passed.

The server stores job times as UTC and sends them with the offset that names the instant. A browser that read one without
its offset would take the UTC clock reading for its own local time. A reminder created through the API runs once through
the real executor, and the page is pinned to a zone east and a zone west of Greenwich, so each check holds or fails with
the stack, not with the zone of the host that runs it:
- the job's card says the next run is in three hours and the last run was minutes ago (a misread time says it is pending or
  eleven hours away, and hours ago), the panel's expiry input holds the expiry on the viewer's clock, and its run list shows
  the start of the run in the viewer's zone;
- the heartbeat panel's last and next check, which the scheduler's first run of the heartbeat produces, read on the viewer's
  clock too;
- the panel's expiry editor saves what the viewer sees: pressed unchanged it keeps the stored instant, and a time typed on
  the viewer's clock is stored as the instant it names in the viewer's zone;
- an expiry that has passed is refused by the API with a 400 that says so and by the panel's editor with the message of the
  page's language, and the stored expiry stays as it was.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: the real Chrome session, the zone pin, the loopback API helpers and the settings page opener)
- tests.support.cron_time_wire_probes (POS: the page-side scripts that read the card and the heartbeat panel, open the panel, set
  the expiry and press Save)
- tests.support.cron_page_copy::cron_messages, heartbeat_messages, relative_time_messages (POS: the copy the page must show, so
  the test follows it instead of restating it)
- POST /api/v1/cron/, POST /api/v1/cron/{id}/trigger, GET /api/v1/cron/{id}[/runs], PATCH /api/v1/cron/{id} (POS: the real
  executor, run records and job routes that the page reads)
- POST /api/v1/cron/heartbeat/enable|disable, GET /api/v1/cron/heartbeat/status (POS: the heartbeat the real scheduler runs)

[OUTPUT]
- In both zones: the card has the line ``timeHours`` for three and a last-run line of just now or a few minutes ago, the expiry
  input equals the expiry's own parts on the page's clock (which differs from the UTC clock), and the run list shows the run's
  start as the page's locale formats it
- In both zones: the heartbeat panel's last-check and next-check lines carry the heartbeat's own times as the page's locale
  formats them on the page's clock, which differs from what the same server texts read as local times
- In both zones: the editor's unchanged Save leaves the stored expiry as it was to the minute, and a typed time ends as the
  instant it names in that zone, the page confirming each save with the ``expiresAtUpdated`` message
- A past expiry sent to PATCH answers 400 "has already passed"; typed into the panel it ends in the ``expiresAtPast`` message;
  neither changes the stored expiry

[POS]
Executor -> run record -> job routes -> cron page, and scheduler -> heartbeat status -> heartbeat panel, with nothing mocked.
The reminder runner needs no model, and the heartbeat's run is recorded whatever its result, so the runs come without any
external service.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.support.chrome_mcp_e2e import (
    emulated_time_zone,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    http_json_once,
    open_settings_subroute,
    prepare_e2e_ui_session,
    reload_mcp_page,
    wait_for_state,
    warm_ui_route,
)
from tests.support.cron_page_copy import cron_messages, heartbeat_messages, relative_time_messages
from tests.support.cron_time_wire_probes import CARD, HEARTBEAT, HOST_PRELUDE, OPEN_PANEL, SET_EXPIRY_AND_SAVE, probe

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600)]

_EAST = "Asia/Shanghai"
_WEST = "America/Los_Angeles"
# A time the user types into the expiry input: a wall-clock time without a zone, read on the page's own clock.
_PICKED = "2031-07-15T09:30"

_INTERVAL_HOURS = 3
_EXPIRY_AHEAD = timedelta(hours=5)
_RUN_TIMEOUT_SEC = 90.0
# The card's age of the last run is rounded down to whole minutes, and the page reads it a little after the test does.
_LAST_RUN_SLACK_MINUTES = 2
# A cold dev server compiles the settings page on first use, and a host under load takes far longer than an idle one.
_PAGE_TIMEOUT_SEC = 120.0
# The heartbeat is set to fire at the minute two ahead of the enabling; its first run is waited for this long.
_HEARTBEAT_RUN_TIMEOUT_SEC = 240.0


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_utc(text: str) -> datetime:
    """A time the server sends as an instant; a text without an offset is taken as UTC."""
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class _Reminder:
    job_id: str
    name: str
    expires_at: datetime


@contextmanager
def _reminder(api_url: str) -> Iterator[_Reminder]:
    """A zero-model reminder that runs every three hours and expires in five; removed with its runs on exit.

    The name is unique, so the page's list can be told which card is the job's. A run delivers to a host that never resolves,
    so no run leaves the machine.
    """
    token = uuid.uuid4().hex[:8]
    name = f"e2e time wire {token}"
    expires_at = datetime.now(UTC).replace(microsecond=0) + _EXPIRY_AHEAD
    job = http_json(
        "POST",
        f"{api_url}/api/v1/cron/",
        {
            "name": name,
            "job_type": "reminder",
            "prompt": "Time wire probe",
            "schedule": {"kind": "interval", "interval_ms": _INTERVAL_HOURS * 3_600_000},
            "expires_at": _utc_text(expires_at),
            "delivery": {"channel": "webhook", "target": f"https://e2e-time-wire.invalid/{token}"},
        },
    )
    job_id = job.get("id") if isinstance(job, dict) else None
    assert isinstance(job_id, str), job
    try:
        yield _Reminder(job_id, name, expires_at)
    finally:
        # Removes the job together with its runs. A failure here chains onto a failing body, so neither is hidden.
        http_json("DELETE", f"{api_url}/api/v1/cron/{job_id}", expected_statuses=frozenset({204}))


def _stored_expiry(api_url: str, job_id: str) -> datetime:
    job = http_json("GET", f"{api_url}/api/v1/cron/{job_id}")
    assert isinstance(job, dict) and job.get("expires_at"), job
    return _as_utc(str(job["expires_at"]))


def _start_of_a_run(api_url: str, job_id: str) -> datetime:
    """Run the job once by hand and return when its run record says it started."""
    http_json("POST", f"{api_url}/api/v1/cron/{job_id}/trigger", expected_statuses=frozenset({202}))
    deadline = time.monotonic() + _RUN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        runs = http_json("GET", f"{api_url}/api/v1/cron/{job_id}/runs?limit=1&offset=0")
        items = runs.get("items") if isinstance(runs, dict) else None
        if isinstance(items, list) and items and isinstance(items[0], dict) and items[0].get("finished_at"):
            return _as_utc(str(items[0]["started_at"]))
        time.sleep(1.0)
    raise AssertionError(f"no finished run within {_RUN_TIMEOUT_SEC:.0f}s of triggering job {job_id}")


def _epoch_ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def _last_run_lines(locale: str, started_at: datetime) -> set[str]:
    """What the card may say of a run that began at ``started_at`` when it is read now: just now, or some minutes ago."""
    label = cron_messages(locale)["lastRunLabel"]
    relative = relative_time_messages(locale)
    minutes = int((datetime.now(UTC) - started_at).total_seconds() // 60) + _LAST_RUN_SLACK_MINUTES
    phrases = [relative["justNow"], *(relative["minutesAgo"].replace("{count}", str(count)) for count in range(1, minutes + 1))]
    return {f"{label}: {phrase}" for phrase in phrases}


@dataclass(frozen=True)
class _Heartbeat:
    """The heartbeat's last and next check as the status route sends them: texts that name UTC."""

    last_run_at: str
    next_run_at: str


def _next_heartbeat_run(api_url: str, previous_run_at: object) -> _Heartbeat:
    """The heartbeat's checks once it has run after ``previous_run_at``, the last run of an earlier enabling if there was one."""
    deadline = time.monotonic() + _HEARTBEAT_RUN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        status = http_json("GET", f"{api_url}/api/v1/cron/heartbeat/status")
        if isinstance(status, dict) and status.get("last_run_at") not in (None, previous_run_at):
            return _Heartbeat(str(status["last_run_at"]), str(status["next_run_at"]))
        time.sleep(5.0)
    raise AssertionError(f"the heartbeat did not run within {_HEARTBEAT_RUN_TIMEOUT_SEC:.0f}s of being enabled")


@contextmanager
def _heartbeat_that_has_run(api_url: str) -> Iterator[_Heartbeat]:
    """Enable the heartbeat to fire at a minute shortly ahead, wait until it has run, and disable it again on exit.

    There is one heartbeat per instance and enabling it replaces the user's settings, so a heartbeat that is already on is
    left alone: a Chrome E2E runs on an isolated runtime, where there is none. The run needs no model to be recorded.
    """
    before = http_json("GET", f"{api_url}/api/v1/cron/heartbeat/status")
    assert isinstance(before, dict) and before.get("enabled") is False, f"the heartbeat is in use, so it is left alone: {before}"
    minute = (datetime.now(UTC) + timedelta(minutes=2)).minute
    schedule: dict[str, object] = {"schedule_kind": "cron", "cron_expr": f"{minute} * * * *", "timezone": "UTC"}
    http_json("POST", f"{api_url}/api/v1/cron/heartbeat/enable", schedule)
    try:
        yield _next_heartbeat_run(api_url, before.get("last_run_at"))
    finally:
        http_json("POST", f"{api_url}/api/v1/cron/heartbeat/disable")


def _check_heartbeat_times_on_the_viewers_clock(time_zone: str, beat: _Heartbeat) -> None:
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
                "lastMs": _epoch_ms(_as_utc(beat.last_run_at)),
                "nextMs": _epoch_ms(_as_utc(beat.next_run_at)),
                "nextText": beat.next_run_at,
            }
            shown = wait_for_state(
                client, page, probe(HOST_PRELUDE, HEARTBEAT, spec=spec), timeout_sec=_PAGE_TIMEOUT_SEC, page_url=page_url
            )
            assert shown["zone"] == time_zone, shown
            # The last check is followed by the result of the run in the same line.
            assert str(shown["last"]).startswith(str(shown["expectedLast"])), shown
            assert shown["next"] == shown["expectedNext"], shown
            # The viewer's clock must differ from the one a misread server text gives, or a misreading panel would pass.
            assert shown["expectedNext"] != shown["misreadNext"], shown


def _check_times_on_the_viewers_clock(time_zone: str) -> None:
    api_url = get_e2e_api_url()
    with _reminder(api_url) as job:
        started_at = _start_of_a_run(api_url, job.job_id)
        prepare_e2e_ui_session(api_url)
        warm_ui_route("/settings/cron")
        page_url = f"{get_e2e_ui_url().rstrip('/')}/settings/cron"
        with open_settings_subroute("/settings/cron", timeout_ms=90_000) as (client, page):
            with emulated_time_zone(client, page, time_zone):
                # The list is drawn again under the pinned zone: a page that was already open read its times in the zone it
                # started in.
                reload_mcp_page(client, page, target_url=page_url, timeout_ms=90_000)
                card = wait_for_state(
                    client, page, probe(HOST_PRELUDE, CARD, name=job.name), timeout_sec=_PAGE_TIMEOUT_SEC, page_url=page_url
                )
                assert card["zone"] == time_zone, card
                locale = str(card["lang"])
                messages = cron_messages(locale)
                lines = card["lines"]
                assert isinstance(lines, list), card
                # A time read in the wrong zone shifts the next run by the zone's offset (it reads as pending, or as eleven
                # hours away), and the last run by the same offset (it reads as hours ago) wherever the shift is into the past.
                assert messages["timeHours"].replace("{value}", str(_INTERVAL_HOURS)) in lines, card
                last_runs = [line for line in lines if str(line).startswith(f"{messages['lastRunLabel']}: ")]
                assert len(last_runs) == 1 and last_runs[0] in _last_run_lines(locale, started_at), card

                spec = {
                    "expiresMs": _epoch_ms(job.expires_at),
                    "startedMs": _epoch_ms(started_at),
                    "expiresLabel": messages["expiresAtLabel"],
                    "requireStart": False,
                }
                panel = wait_for_state(
                    client,
                    page,
                    probe(HOST_PRELUDE, OPEN_PANEL, name=job.name, spec=spec),
                    timeout_sec=_PAGE_TIMEOUT_SEC,
                    page_url=page_url,
                )
                assert panel["value"] == panel["expected"], panel
                # The viewer's clock must differ from the UTC clock, or a page that showed the UTC text would pass.
                assert panel["expected"] != job.expires_at.strftime("%Y-%m-%dT%H:%M"), panel
                wait_for_state(
                    client,
                    page,
                    probe(HOST_PRELUDE, OPEN_PANEL, name=job.name, spec={**spec, "requireStart": True}),
                    timeout_sec=_PAGE_TIMEOUT_SEC,
                    page_url=page_url,
                )


def _save_expiry(time_zone: str, job: _Reminder, shown: datetime, text: str | None) -> None:
    """Open ``job``'s panel on a page whose clock is in ``time_zone``, check that its expiry input shows the stored expiry
    ``shown`` on that clock, type ``text`` into it (``None`` keeps what it shows) and press Save, as a user does."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    warm_ui_route("/settings/cron")
    page_url = f"{get_e2e_ui_url().rstrip('/')}/settings/cron"
    with open_settings_subroute("/settings/cron", timeout_ms=90_000) as (client, page):
        with emulated_time_zone(client, page, time_zone):
            # A fresh load: the save's confirmation is told apart by a mark on the document, which a reload clears.
            reload_mcp_page(client, page, target_url=page_url, timeout_ms=90_000)
            card = wait_for_state(
                client, page, probe(HOST_PRELUDE, CARD, name=job.name), timeout_sec=_PAGE_TIMEOUT_SEC, page_url=page_url
            )
            messages = cron_messages(str(card["lang"]))
            spec = {
                "expiresMs": _epoch_ms(shown),
                "startedMs": 0,
                "expiresLabel": messages["expiresAtLabel"],
                "requireStart": False,
            }
            panel = wait_for_state(
                client,
                page,
                probe(HOST_PRELUDE, OPEN_PANEL, name=job.name, spec=spec),
                timeout_sec=_PAGE_TIMEOUT_SEC,
                page_url=page_url,
            )
            assert card["zone"] == time_zone and panel["value"] == panel["expected"], (card, panel)
            save = {"text": text, "saveLabel": messages["save"], "message": messages["expiresAtUpdated"]}
            wait_for_state(
                client,
                page,
                probe(HOST_PRELUDE, SET_EXPIRY_AND_SAVE, spec=save),
                timeout_sec=_PAGE_TIMEOUT_SEC,
                page_url=page_url,
            )


def _picked_instant(time_zone: str) -> datetime:
    """The instant ``_PICKED`` names when it is typed on a page whose clock is in ``time_zone``."""
    return datetime.fromisoformat(_PICKED).replace(tzinfo=ZoneInfo(time_zone)).astimezone(UTC)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
def test_cron_page_shows_server_times_on_the_viewers_clock_east_of_utc() -> None:
    _check_times_on_the_viewers_clock(_EAST)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
def test_cron_page_shows_server_times_on_the_viewers_clock_west_of_utc() -> None:
    _check_times_on_the_viewers_clock(_WEST)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
def test_heartbeat_panel_shows_its_checks_on_the_viewers_clock_east_and_west_of_utc() -> None:
    with _heartbeat_that_has_run(get_e2e_api_url()) as beat:
        for time_zone in (_EAST, _WEST):
            _check_heartbeat_times_on_the_viewers_clock(time_zone, beat)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
def test_expiry_editor_saves_the_time_the_viewer_sees_east_and_west_of_utc() -> None:
    api_url = get_e2e_api_url()
    with _reminder(api_url) as job:
        for time_zone in (_EAST, _WEST):
            before = _stored_expiry(api_url, job.job_id)
            _save_expiry(time_zone, job, before, None)
            # The input holds the expiry to the minute on the viewer's clock, so saving it unchanged keeps the instant to the
            # minute, whatever the zone's offset. A save that read the text in another zone than it was written in moves it.
            assert _stored_expiry(api_url, job.job_id) == before.replace(second=0), (time_zone, before)

            _save_expiry(time_zone, job, _stored_expiry(api_url, job.job_id), _PICKED)
            assert _stored_expiry(api_url, job.job_id) == _picked_instant(time_zone), time_zone


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
def test_a_past_expiry_is_refused_by_the_api_and_by_the_page() -> None:
    api_url = get_e2e_api_url()
    with _reminder(api_url) as job:
        yesterday = datetime.now(UTC) - timedelta(days=1)
        status, body = http_json_once("PATCH", f"{api_url}/api/v1/cron/{job.job_id}", {"expires_at": _utc_text(yesterday)})
        assert status == 400 and "has already passed" in json.dumps(body), (status, body)
        assert _stored_expiry(api_url, job.job_id) == job.expires_at

        prepare_e2e_ui_session(api_url)
        warm_ui_route("/settings/cron")
        page_url = f"{get_e2e_ui_url().rstrip('/')}/settings/cron"
        with open_settings_subroute("/settings/cron", timeout_ms=90_000) as (client, page):
            card = wait_for_state(
                client, page, probe(HOST_PRELUDE, CARD, name=job.name), timeout_sec=_PAGE_TIMEOUT_SEC, page_url=page_url
            )
            messages = cron_messages(str(card["lang"]))
            spec = {"expiresMs": _epoch_ms(job.expires_at), "startedMs": 0, "expiresLabel": messages["expiresAtLabel"]}
            wait_for_state(
                client,
                page,
                probe(HOST_PRELUDE, OPEN_PANEL, name=job.name, spec={**spec, "requireStart": False}),
                timeout_sec=_PAGE_TIMEOUT_SEC,
                page_url=page_url,
            )
            save = {"daysAgo": 1, "saveLabel": messages["save"], "message": messages["expiresAtPast"]}
            wait_for_state(
                client,
                page,
                probe(HOST_PRELUDE, SET_EXPIRY_AND_SAVE, spec=save),
                timeout_sec=_PAGE_TIMEOUT_SEC,
                page_url=page_url,
            )
            assert _stored_expiry(api_url, job.job_id) == job.expires_at
