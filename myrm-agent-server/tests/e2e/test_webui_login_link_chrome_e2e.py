"""Chrome E2E: the WebUI link Settings copies opens the app, and is good only for the credential state it was issued under.

Real business flows on a private backend, no mock. The admin works in Settings > System, a link's recipient on the login
and setup pages, and what the backend then holds is read back through the product's own WebUI auth API
(`tests/support/webui_link_browser.py` has the steps).

First admin (a backend that has none)::

    the user copies the entry link in Settings, and links handed out earlier are still lying around
    -> the browser opens the copied link: the setup page creates the first admin and the app opens
    -> a leftover link on the setup page is refused (400, "Invalid or expired setup token"), as it is on the login page's
       token exchange (401): creating the admin retired every link issued before it.

Entry link (the admin exists)::

    the admin copies the entry link in Settings
    -> the browser opens the copied link: the login page's token exchange succeeds (200), the app opens, and the link is
       spent (a second exchange is refused, 401).

Password change and password requirement (the admin exists)::

    the admin issues a login link, then changes the password (or switches "Require password" on) in Settings
    -> a browser opens the old link: the login page's token exchange is refused (401)
    -> the admin issues a new link
    -> the browser opens the new link: the exchange succeeds (200), the app opens, and the link is spent.

A local WebUI trusts loopback browsers, so every link ends in the app: the status of the page's own token-exchange request
is the one thing that tells an accepted link from a refused one.

A persistent isolated runtime keeps its admin between runs. The first-admin test needs a runtime that has none and skips
otherwise (`./myrm-dev isolate <id> release` gives it one); the others end on the password and the protection setting
their next run starts from. The backend issues ten links an hour by default and one run of each test uses eight of them
between them: release the runtime when a run is answered with 429.

Formal runs, one test per run::

    ./myrm-dev test --detach -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_webui_login_link_chrome_e2e.py::<test name>
"""

from __future__ import annotations

from contextlib import suppress

import httpx
import pytest

from tests.support.chrome_mcp_e2e import (
    _warm_ui_parallel_wait_sec,
    dismiss_blocking_modals,
    get_e2e_api_url,
    guarded_httpx_request,
    open_settings_subroute,
    prepare_e2e_ui_session,
    warm_ui_route,
)
from tests.support.webui_link_browser import (
    NEW_PASSWORD,
    PASSWORD,
    STALE_LINK_REFUSAL,
    USERNAME,
    admin_configured,
    auth_call,
    change_password_in_settings,
    copy_entry_link,
    exchange_status,
    issue_token,
    open_login_link,
    page_origin,
    require_password_in_settings,
    setup_page_refusal,
    sign_in_as_admin,
    submit_setup_form,
    wait_for_app,
)


def _warm_routes(api_url: str, *routes: str) -> None:
    """Routes compile on first request: warm them, and mark onboarding done, before the browser opens one."""
    prepare_e2e_ui_session(api_url)
    for route in routes:
        warm_ui_route(route)
    warm_ui_route("/settings/system", timeout_sec=_warm_ui_parallel_wait_sec(180.0))


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_the_first_admin_retires_the_links_issued_before_it() -> None:
    api_url = get_e2e_api_url().rstrip("/")

    with httpx.Client() as client:
        if admin_configured(client, api_url):
            pytest.skip("this runtime already has an admin: release the isolated runtime to start without one")
        _warm_routes(api_url, "/settings", "/auth/setup", "/auth/login", "/")

        # Links the backend handed out before the user reached Settings, e.g. the ones its startup banner printed.
        leftover_for_setup, leftover_for_login = issue_token(client, api_url), issue_token(client, api_url)

        with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
            dismiss_blocking_modals(browser, page)
            link, origin = copy_entry_link(browser, page, admin_exists=False)
            assert link.startswith(f"{origin}/auth/setup?token="), f"Settings copied an unexpected link: {link}"

            assert submit_setup_form(browser, page, link, PASSWORD) == 200, "the copied link did not create the first admin"
            wait_for_app(browser, page)

            stale_setup_link = f"{origin}/auth/setup?token={leftover_for_setup}"
            assert submit_setup_form(browser, page, stale_setup_link, PASSWORD) == 400, (
                "a link issued before the first admin still works on the setup page"
            )
            refusal = setup_page_refusal(browser, page)
            assert refusal == STALE_LINK_REFUSAL, f"the setup page showed {refusal!r}"

            assert exchange_status(browser, page, origin, leftover_for_login) == 401, (
                "a link issued before the first admin still works on the login page"
            )

        assert admin_configured(client, api_url)
        auth_call(client, api_url, "POST", "login", username=USERNAME, password=PASSWORD)
        for spent_or_retired in (link.split("token=", 1)[1], leftover_for_setup, leftover_for_login):
            auth_call(client, api_url, "POST", "token-exchange", expect=401, temp_token=spent_or_retired)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_the_link_copied_in_settings_once_the_admin_exists_opens_the_app_once() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    _warm_routes(api_url, "/settings", "/auth/login", "/")

    with httpx.Client() as client:
        sign_in_as_admin(client, api_url)
        # A persistent runtime may have been left with the password required: start from the switch being off.
        auth_call(client, api_url, "PUT", "protection", require_password=False)

        with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
            dismiss_blocking_modals(browser, page)
            link, origin = copy_entry_link(browser, page, admin_exists=True)
            assert link.startswith(f"{origin}/auth/login?token="), f"Settings copied an unexpected link: {link}"

            assert open_login_link(browser, page, link) == 200, "the login page refused the link Settings copied"
            wait_for_app(browser, page)

        # The browser's own exchange spent the link on this backend.
        auth_call(client, api_url, "POST", "token-exchange", expect=401, temp_token=link.split("token=", 1)[1])


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_a_password_change_retires_login_links_issued_before_it() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    _warm_routes(api_url, "/settings", "/auth/login", "/")

    password = PASSWORD
    with httpx.Client() as client:
        try:
            sign_in_as_admin(client, api_url)
            old_token = issue_token(client, api_url)

            with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
                dismiss_blocking_modals(browser, page)
                origin = page_origin(browser, page)

                # Set before the click, so the cleanup also covers a change whose answer never reached the test.
                password = NEW_PASSWORD
                assert change_password_in_settings(browser, page, PASSWORD, NEW_PASSWORD) == 200, (
                    "Settings refused the password change"
                )
                # The form changed the backend's password, not just its own state; signing in gives the jar a session again.
                auth_call(client, api_url, "POST", "login", username=USERNAME, password=NEW_PASSWORD)

                assert exchange_status(browser, page, origin, old_token) == 401, (
                    "a link issued before the password change still works"
                )

                new_token = issue_token(client, api_url)
                assert exchange_status(browser, page, origin, new_token) == 200, (
                    "a link issued after the password change was refused"
                )
                wait_for_app(browser, page)
                # The browser's own exchange spent the link on this backend.
                auth_call(client, api_url, "POST", "token-exchange", expect=401, temp_token=new_token)
        finally:
            # A persistent runtime keeps the admin: end on the password the next run starts from.
            if password != PASSWORD:
                with suppress(httpx.HTTPError):
                    guarded_httpx_request(
                        client,
                        "POST",
                        f"{api_url}/webui/auth/change-password",
                        json={"current_password": password, "new_password": PASSWORD},
                        timeout=30.0,
                    )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_requiring_the_password_retires_login_links_issued_before_it() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    _warm_routes(api_url, "/settings", "/auth/login", "/")

    with httpx.Client() as client:
        try:
            sign_in_as_admin(client, api_url)
            # A persistent runtime may have been left with the password required: start from the switch being off.
            auth_call(client, api_url, "PUT", "protection", require_password=False)
            old_token = issue_token(client, api_url)

            with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
                dismiss_blocking_modals(browser, page)
                origin = page_origin(browser, page)

                assert require_password_in_settings(browser, page) == 200, "Settings refused to require the password"
                assert auth_call(client, api_url, "GET", "protection")["require_password"] is True

                assert exchange_status(browser, page, origin, old_token) == 401, (
                    "a link issued before the password was required still works"
                )

                new_token = issue_token(client, api_url)
                assert exchange_status(browser, page, origin, new_token) == 200, (
                    "a link issued after the password was required was refused"
                )
                wait_for_app(browser, page)
        finally:
            # A persistent runtime keeps the setting: end on the one the next run starts from.
            with suppress(httpx.HTTPError):
                guarded_httpx_request(
                    client, "PUT", f"{api_url}/webui/auth/protection", json={"require_password": False}, timeout=30.0
                )
