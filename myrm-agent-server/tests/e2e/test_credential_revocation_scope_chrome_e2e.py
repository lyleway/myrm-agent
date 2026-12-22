"""Chrome E2E: which actions retire a signed-in browser's connections, and what the browser that asked for the change keeps.

Real business flows on a private backend, no mock. The setup is the one of `test_credential_revocation_chrome_e2e.py`, whose
docstring tells how the probes watch what the server does to a signed-in browser's connections
(`tests/support/revocation_browser.py` has the steps).

What cuts and what does not (the password is required, the browser signed in with a login link)::

    a password change the current password refuses (400) is asked for by anyone: nothing is cut
    "Require password" is switched off: nothing is cut
    -> switched on again, the browser's stream ends cleanly and its terminal socket closes with 4401

The machine's own page (nothing requires a password; the page is the local machine's own)::

    "Require password" is switched on in Settings
    -> the app's own workspace stream stays connected and is not reconnected: a loopback page is not a session to retire

The browser that changes its own password::

    the page changes the admin password itself
    -> its connections end like anyone's, and the answer carried it a new session: a stream it opens afterwards is one of that
       session, so the next revocation ends it too (a stream that were not one would be a loopback request, which no change retires)

Formal runs, one test per run::

    ./myrm-dev test --detach -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_credential_revocation_scope_chrome_e2e.py::<test name>
"""

from __future__ import annotations

import time

import httpx
import pytest

from tests.support.chrome_mcp_e2e import dismiss_blocking_modals, get_e2e_api_url, open_settings_subroute
from tests.support.revocation_browser import (
    SESSION_STREAM,
    assert_connections_held,
    end_terminal,
    hold_connections,
    read_probe,
    request_json_from_page,
    restore_admin_account,
    start_stream_probe,
    wait_for_stream_ended,
    wait_for_terminal_revoked,
    watch_workspace_stream,
    workspace_stream_state,
)
from tests.support.webui_link_browser import (
    NEW_PASSWORD,
    PASSWORD,
    USERNAME,
    auth_call,
    require_password_in_settings,
    sign_in_as_admin,
    wait_for_app,
    warm_routes,
)

_WRONG_PASSWORD = "Wr0ng!Pass-9"
_NEW_STREAM = "afterChangeStream"
_OBSERVATION_SEC = 3.0
_QUIET_SEC = 2.0
# Longer than the second the app waits before it reconnects a stream: one that was cut would have been reconnected by now.
_RECONNECT_WINDOW_SEC = 6.0


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_a_refused_change_and_switching_the_requirement_off_cut_nothing_but_switching_it_on_does() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    warm_routes(api_url, "/settings", "/auth/login", "/")

    terminal_id = ""
    with httpx.Client() as admin:
        try:
            sign_in_as_admin(admin, api_url)
            auth_call(admin, api_url, "PUT", "protection", require_password=True)

            with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
                dismiss_blocking_modals(browser, page)
                terminal_id = hold_connections(browser, page, admin, api_url)
                assert_connections_held(browser, page, for_sec=_OBSERVATION_SEC)

                # The route is public: anyone may ask, and only the right current password changes anything.
                auth_call(
                    admin,
                    api_url,
                    "POST",
                    "change-password",
                    expect=400,
                    current_password=_WRONG_PASSWORD,
                    new_password=NEW_PASSWORD,
                )
                assert_connections_held(browser, page, for_sec=_QUIET_SEC)

                auth_call(admin, api_url, "PUT", "protection", require_password=False)
                assert_connections_held(browser, page, for_sec=_QUIET_SEC)

                auth_call(admin, api_url, "PUT", "protection", require_password=True)
                closed = wait_for_terminal_revoked(browser, page)
                ended = wait_for_stream_ended(browser, page, SESSION_STREAM)
                print(f"REVOCATION_SCOPE: terminal={closed} stream={ended}", flush=True)
        finally:
            if terminal_id:
                end_terminal(admin, api_url, PASSWORD, terminal_id)
            restore_admin_account(admin, api_url, PASSWORD)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_switching_the_requirement_on_in_settings_leaves_the_local_page_connected() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    warm_routes(api_url, "/settings", "/auth/login", "/")

    with httpx.Client() as admin:
        try:
            sign_in_as_admin(admin, api_url)
            # A persistent runtime may have been left with the password required: start from the switch being off.
            auth_call(admin, api_url, "PUT", "protection", require_password=False)

            with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
                dismiss_blocking_modals(browser, page)
                watch_workspace_stream(browser, page)

                assert require_password_in_settings(browser, page) == 200, "Settings refused to require the password"
                assert auth_call(admin, api_url, "GET", "protection")["require_password"] is True

                time.sleep(_RECONNECT_WINDOW_SEC)
                connected, reconnects = workspace_stream_state(browser, page)
                assert connected is True and reconnects == 0, (
                    f"the page's workspace stream was cut when the password was required: connected={connected} reconnects={reconnects}"
                )
                wait_for_app(browser, page)
        finally:
            restore_admin_account(admin, api_url, PASSWORD)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_the_browser_that_changes_its_own_password_loses_its_connections_and_gets_a_new_session() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    warm_routes(api_url, "/settings", "/auth/login", "/")

    password = PASSWORD
    terminal_id = ""
    with httpx.Client() as admin:
        try:
            sign_in_as_admin(admin, api_url)
            auth_call(admin, api_url, "PUT", "protection", require_password=True)

            with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
                dismiss_blocking_modals(browser, page)
                terminal_id = hold_connections(browser, page, admin, api_url)
                assert_connections_held(browser, page, for_sec=_OBSERVATION_SEC)

                # Set before the call, so the cleanup also covers a change whose answer never reached the test.
                password = NEW_PASSWORD
                status, _ = request_json_from_page(
                    browser,
                    page,
                    "POST",
                    "/webui/auth/change-password",
                    {"current_password": PASSWORD, "new_password": NEW_PASSWORD},
                )
                assert status == 200, f"the page's own password change answered {status}"

                # The server cannot tell the one who asked from anyone holding the same cookie, so the asker's own end too.
                wait_for_terminal_revoked(browser, page)
                wait_for_stream_ended(browser, page, SESSION_STREAM)

                start_stream_probe(browser, page, _NEW_STREAM, with_session=True)
                time.sleep(_OBSERVATION_SEC)
                opened = read_probe(browser, page, _NEW_STREAM)
                assert opened["status"] in ("pending", "open") and opened["httpStatus"] in (None, 200), (
                    f"the browser's stream after its own change was refused or cut: {opened}"
                )

                # Only a stream of the new session is retired by the next change: it was opened with the cookie the answer set.
                auth_call(admin, api_url, "POST", "login", username=USERNAME, password=NEW_PASSWORD)
                auth_call(admin, api_url, "POST", "change-password", current_password=NEW_PASSWORD, new_password=PASSWORD)
                password = PASSWORD
                ended = wait_for_stream_ended(browser, page, _NEW_STREAM)
                print(f"REVOCATION_OWN_CHANGE: stream_after_change={ended}", flush=True)
        finally:
            if terminal_id:
                end_terminal(admin, api_url, password, terminal_id)
            restore_admin_account(admin, api_url, password)
