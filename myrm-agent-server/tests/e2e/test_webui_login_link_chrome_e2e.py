"""Chrome E2E: a password change retires the login links issued before it, as the real login page sees it.

Real business flow on a private backend, no mock; every state change goes through the product's own WebUI auth API:

    the admin issues a login link, then changes the password
    -> a browser opens the old link: the login page's token exchange is refused (401)
    -> the admin issues a new link with the session the password change returned
    -> the browser opens the new link: the exchange succeeds (200), the app opens, and the link is spent.

A local WebUI trusts loopback browsers, so every link ends in the app. What the page was told is read from the Resource
Timing entry of its own token-exchange request, which only a same-origin request exposes: the isolated runtime reaches
its API through the UI origin.

A persistent isolated runtime keeps the admin between runs, which end on the password the next one starts from. The
backend issues ten links an hour by default and a run uses two or three of them: release the runtime
(`./myrm-dev isolate <id> release`) when a run is answered with 429.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_webui_login_link_chrome_e2e.py::test_a_password_change_retires_login_links_issued_before_it
"""

from __future__ import annotations

from contextlib import suppress
from typing import cast

import httpx
import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    guarded_httpx_request,
    navigate_mcp_page,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)

_USERNAME = "admin"
_PASSWORD = "Str0ng!Pass-1"
_NEW_PASSWORD = "Str0ng!Pass-2"
_PAGE_WAIT_SEC = 120.0

# The status the login page's own token-exchange request got; the entry exists once the request has completed.
_EXCHANGE_STATUS_JS = """(() => {
  const exchange = performance.getEntriesByType('resource').find((entry) => entry.name.endsWith('/webui/auth/token-exchange'));
  const status = exchange ? exchange.responseStatus : 0;
  return { ready: status > 0, requested: Boolean(exchange), status, pathname: location.pathname };
})()"""

_APP_SHELL_JS = """(() => ({
  ready: !location.pathname.startsWith('/auth') && !!document.querySelector('[data-testid="app-layout"]'),
  pathname: location.pathname,
}))()"""


def _auth_call(
    client: httpx.Client, api_url: str, method: str, path: str, *, expect: int = 200, **body: object
) -> dict[str, object]:
    """One WebUI auth API call on the admin's cookie jar; the backend must answer with the expected status."""
    response = cast(
        httpx.Response,
        guarded_httpx_request(client, method, f"{api_url}/webui/auth/{path}", json=body or None, timeout=30.0),
    )
    assert response.status_code == expect, f"{method} {path} answered {response.status_code}: {response.text[:300]}"
    payload = response.json()
    assert isinstance(payload, dict), payload
    return payload


def _issue_token(client: httpx.Client, api_url: str) -> str:
    token = _auth_call(client, api_url, "POST", "generate-setup-token")["temp_token"]
    assert isinstance(token, str) and token, token
    return token


def _sign_in_as_admin(client: httpx.Client, api_url: str) -> None:
    """Create the first admin as the setup page does, or sign in as the one an earlier run left on a persistent runtime."""
    if _auth_call(client, api_url, "GET", "protection")["admin_configured"] is True:
        _auth_call(client, api_url, "POST", "login", username=_USERNAME, password=_PASSWORD)
        return
    _auth_call(client, api_url, "POST", "setup", temp_token=_issue_token(client, api_url), username=_USERNAME, password=_PASSWORD)


def _exchange_status(browser: ChromeMcpClient, page: McpPage, ui_url: str, token: str) -> int:
    """Open `/auth/login?token=` the way a link recipient does; returns the status the page's token exchange got."""
    navigate_mcp_page(browser, page, f"{ui_url}/auth/login?token={token}")
    state = wait_for_state(browser, page, _EXCHANGE_STATUS_JS, timeout_sec=_PAGE_WAIT_SEC)
    status = state["status"]
    assert isinstance(status, int), state
    return status


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_a_password_change_retires_login_links_issued_before_it() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    ui_url = get_e2e_ui_url().rstrip("/")
    # Routes compile on first request: warm them, and mark onboarding done, before the browser opens a link.
    prepare_e2e_ui_session(api_url)
    warm_ui_route("/auth/login")
    warm_ui_route("/")

    password = _PASSWORD
    with httpx.Client() as client:
        try:
            _sign_in_as_admin(client, api_url)
            old_token = _issue_token(client, api_url)
            _auth_call(client, api_url, "POST", "change-password", current_password=password, new_password=_NEW_PASSWORD)
            password = _NEW_PASSWORD

            with open_mcp_page("about:blank", timeout_ms=90_000) as (browser, page):
                assert _exchange_status(browser, page, ui_url, old_token) == 401, (
                    "a link issued before the password change still works"
                )

                new_token = _issue_token(client, api_url)
                assert _exchange_status(browser, page, ui_url, new_token) == 200, (
                    "a link issued after the password change was refused"
                )
                wait_for_state(browser, page, _APP_SHELL_JS, timeout_sec=_PAGE_WAIT_SEC)
                # The browser's own exchange spent the link on this backend.
                _auth_call(client, api_url, "POST", "token-exchange", expect=401, temp_token=new_token)
        finally:
            # A persistent runtime keeps the admin: end on the password the next run starts from.
            if password != _PASSWORD:
                with suppress(httpx.HTTPError):
                    guarded_httpx_request(
                        client,
                        "POST",
                        f"{api_url}/webui/auth/change-password",
                        json={"current_password": password, "new_password": _PASSWORD},
                        timeout=30.0,
                    )
