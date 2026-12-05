"""Chrome E2E: the Authorize button of an MCP server, from the click to the badge, the way a user uses it.

Real business flow on the real WebUI, no mock. The provider is a server on loopback (``tests/support/oauth_provider_standin.py``)
that redirects the browser and redeems codes the way a real one does, with PKCE; everything else is the product's own:

    the MCP settings page lists a server that asks for OAuth and the user clicks Authorize
    -> the page starts the attempt and opens the authorization window, which Chrome opens for a click only
    -> the provider sends that window to the redirect URI the page named, the backend exchanges the code and the window
       closes itself
    -> the page, which polls the attempt, shows the OAuth badge and Disconnect, and a click on Disconnect takes both away

A refusal and a token endpoint nobody answers leave the window open on a page that says why, the page reports the failure and
offers Authorize again, and the click after a refusal opens a window for a new attempt.

A WebUI served from its users' own origin names that origin as the redirect URI and reaches its backend through a proxy: the
window comes back through the proxy, closes itself, and the page opened afresh lists the server as connected.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_mcp_oauth_authorize_flow_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    close_page_target,
    composer,
    dismiss_blocking_modals,
    evaluate_in_target,
    evaluate_with_user_gesture,
    follow_until_closed,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    is_open,
    open_settings_subroute,
    prepare_e2e_ui_session,
    wait_for_page_target,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_mcp_settings_e2e import (
    put_mcp_configs,
    reload_mcp_settings_page,
    seed_empty_mcp_configs,
    wait_for_server_present,
)
from tests.support.oauth_chrome_support import (
    MCP_OAUTH,
    RESULT_PAGE_JS,
    assert_policy_held,
    data_of,
    mcp_connected,
    scripts_of,
    status_of,
)
from tests.support.oauth_provider_standin import LoopbackOAuthProvider, unanswered_endpoint

_SERVER = "e2e-oauth-ui"
_CLIENT_ID = "e2e-ui-client"
_SCOPE = "mcp.read"
_CALLBACK_PATH = f"{MCP_OAUTH}/callback"
_AUTHORIZE = "^(Authorize|授权)$"
_DISCONNECT = "^(Disconnect|断开)$"
_WINDOW_WAIT_SEC = 45.0
_CLOSE_WAIT_SEC = 30.0
_PAGE_WAIT_SEC = 45.0
# The success page closes its window three seconds after it loads; a window still open well after that stays for the user to read.
_STAYS_OPEN_SEC = 6.0
_CONNECTED_TOAST = ("OAuth Connected", "OAuth 授权成功")
_FAILED_TOAST = ("OAuth Failed", "OAuth 授权失败")
_DISCONNECTED_TOAST = ("OAuth Disconnected", "OAuth 已断开")

# The row of the server: what it offers as actions, whether it carries the OAuth badge, and the row itself for a click.
_ROW_LOOKUP_JS = """(() => {
  const row = Array.from(document.querySelectorAll('div[role="button"]')).find(
    (node) => (node.querySelector('p')?.childNodes[0]?.textContent || '').trim() === __SERVER__,
  );
  if (!row) return { found: false };
  const actions = Array.from(row.querySelectorAll('button'), (button) => (button.textContent || '').trim()).filter(Boolean);
  const badge = Array.from(row.querySelectorAll('span')).some((span) => (span.textContent || '').trim() === 'OAuth');
  return { found: true, row, actions, badge };
})()""".replace("__SERVER__", json.dumps(_SERVER))


def _row_state_js(action: str, *, badge: bool) -> str:
    """Ready once the server's row offers the action that matches the pattern ``action`` and shows the OAuth badge or not."""
    return f"""(() => {{
  const state = {_ROW_LOOKUP_JS};
  const pattern = new RegExp({json.dumps(action)});
  const offered = (state.actions || []).some((label) => pattern.test(label));
  return {{ ready: state.found && offered && state.badge === {json.dumps(badge)}, actions: state.actions || null, badge: state.badge ?? null }};
}})()"""


def _click_js(action: str) -> str:
    return f"""(() => {{
  const pattern = new RegExp({json.dumps(action)});
  const row = {_ROW_LOOKUP_JS}.row;
  const button = row && Array.from(row.querySelectorAll('button')).find((b) => pattern.test((b.textContent || '').trim()));
  if (!button) return {{ ok: false, err: 'action-not-found' }};
  button.click();
  return {{ ok: true }};
}})()"""


def _server_config(provider: LoopbackOAuthProvider, *, token_endpoint: str | None = None) -> dict[str, object]:
    """An MCP server that asks for OAuth at ``provider``, as the WebUI stores one; disabled, so nothing connects to it."""
    return {
        "name": _SERVER,
        "type": "streamable_http",
        "url": "https://mcp.example.com/mcp",
        "description": "E2E OAuth authorize probe",
        "enabled": False,
        "headers": {},
        "extra_params": {},
        "oauth": {
            "authorizationEndpoint": provider.authorization_endpoint,
            "tokenEndpoint": token_endpoint or provider.token_endpoint,
            "clientId": _CLIENT_ID,
            "scope": _SCOPE,
        },
    }


@contextmanager
def _settings_page_of(
    provider: LoopbackOAuthProvider, *, token_endpoint: str | None = None
) -> Iterator[tuple[ChromeMcpClient, McpPage]]:
    """The MCP settings page of a backend whose one server asks for OAuth at ``provider``, ready for the click on Authorize."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    try:
        put_mcp_configs([_server_config(provider, token_endpoint=token_endpoint)])
        wait_for_server_present(_SERVER)
        warm_ui_route("/settings/mcp")
        with open_settings_subroute("/settings/mcp", timeout_ms=120_000) as (client, page):
            reload_mcp_settings_page(client, page)
            dismiss_blocking_modals(client, page)
            _wait_for_row(client, page, _AUTHORIZE, badge=False)
            composer.watch_toasts(client, page)
            yield client, page
    finally:
        http_json("DELETE", f"{api_url}{MCP_OAUTH}/{_SERVER}")
        seed_empty_mcp_configs()


def _wait_for_row(client: ChromeMcpClient, page: McpPage, action: str, *, badge: bool) -> None:
    seen = wait_for_state(client, page, _row_state_js(action, badge=badge), timeout_sec=_PAGE_WAIT_SEC)
    assert seen.get("ready") is True, f"the row of {_SERVER} never offered {action} (badge={badge}): {seen}"


def _click(page: McpPage, action: str) -> None:
    """Click ``action`` on the server's row with the user gesture of a real click, which Chrome needs to open a window."""
    clicked = evaluate_with_user_gesture(page, _click_js(action))
    assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked


def _window_the_page_opened(provider: LoopbackOAuthProvider, *, asked_so_far: int) -> tuple[dict[str, str], str]:
    """The authorization request the provider got after ``asked_so_far`` earlier ones, and the id of the window that made it."""
    deadline = time.monotonic() + _WINDOW_WAIT_SEC
    while len(provider.authorization_requests) <= asked_so_far:
        assert time.monotonic() < deadline, "the provider was never asked to authorize: no window opened for the click"
        time.sleep(0.2)
    request = provider.authorization_requests[asked_so_far]
    window = wait_for_page_target(f"state={request['state']}", timeout_sec=_WINDOW_WAIT_SEC)
    return request, window.target_id


def _result_shown_by(window: str) -> dict[str, object]:
    """What the result page in ``window`` shows, once it has rendered."""
    deadline = time.monotonic() + _PAGE_WAIT_SEC
    shown: object = None
    while time.monotonic() < deadline:
        shown = evaluate_in_target(window, RESULT_PAGE_JS)
        if isinstance(shown, dict) and shown.get("ready") is True:
            assert_policy_held(shown)
            return shown
        time.sleep(0.5)
    pytest.fail(f"the window never rendered a result page: {shown}")


def _assert_window_stays_open(window: str) -> None:
    deadline = time.monotonic() + _STAYS_OPEN_SEC
    while time.monotonic() < deadline:
        assert is_open(window), "the failure page closed its window before the user could read it"
        time.sleep(0.5)


def _assert_failure_reported_and_authorize_offered(client: ChromeMcpClient, page: McpPage) -> None:
    composer.wait_for_toast(client, page, *_FAILED_TOAST, timeout_sec=_PAGE_WAIT_SEC)
    _wait_for_row(client, page, _AUTHORIZE, badge=False)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_authorize_opens_a_window_that_closes_itself_and_the_page_shows_the_server_connected_until_disconnect() -> None:
    api_url = get_e2e_api_url()
    with LoopbackOAuthProvider() as provider, _settings_page_of(provider) as (client, page):
        assert provider.authorization_requests == []
        _click(page, _AUTHORIZE)
        request, window = _window_the_page_opened(provider, asked_so_far=0)
        try:
            shown_urls = follow_until_closed(window, timeout_sec=_CLOSE_WAIT_SEC)
        finally:
            close_page_target(window)

        # What the page asked for, and where the window went: back to the redirect URI the page named, with the code.
        assert (request["client_id"], request["scope"]) == (_CLIENT_ID, _SCOPE), request
        redirect = urlsplit(request["redirect_uri"])
        assert redirect.path == _CALLBACK_PATH, request
        # The page names the backend it is bound to, so the provider sends the window straight there.
        assert redirect.netloc == urlsplit(api_url).netloc, request
        landed = urlsplit(shown_urls[-1])
        assert (landed.scheme, landed.netloc, landed.path) == tuple(redirect[:3]), shown_urls
        assert parse_qs(landed.query)["state"] == [request["state"]], shown_urls

        _wait_for_row(client, page, _DISCONNECT, badge=True)
        composer.wait_for_toast(client, page, *_CONNECTED_TOAST, timeout_sec=_PAGE_WAIT_SEC)
        assert status_of(api_url, request["state"]) == "success"
        assert mcp_connected(api_url, _SERVER)
        # The provider redeems a code once, and only with the verifier, client and redirect URI of the request it was
        # issued for: the exchange was made, once, for the request the window carried.
        [exchange] = provider.token_requests
        assert exchange["code"] == parse_qs(landed.query)["code"][0]
        assert exchange["redirect_uri"] == request["redirect_uri"], exchange

        _click(page, _DISCONNECT)
        _wait_for_row(client, page, _AUTHORIZE, badge=False)
        composer.wait_for_toast(client, page, *_DISCONNECTED_TOAST, timeout_sec=_PAGE_WAIT_SEC)
        assert not mcp_connected(api_url, _SERVER)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_refusal_leaves_the_window_open_on_its_reason_and_the_page_offers_authorize_again() -> None:
    api_url = get_e2e_api_url()
    with (
        LoopbackOAuthProvider(decision="deny", explanation="the user said no") as provider,
        _settings_page_of(provider) as (client, page),
    ):
        _click(page, _AUTHORIZE)
        first, window = _window_the_page_opened(provider, asked_so_far=0)
        try:
            shown = _result_shown_by(window)
            assert shown["status"] == 400 and shown["detail"] == "the user said no", shown
            assert shown["heading"] == ["Authorization was not completed", "授权未完成"], shown
            assert scripts_of(shown) == [], "a failure page must not close its window"
            _assert_window_stays_open(window)
        finally:
            close_page_target(window)

        _assert_failure_reported_and_authorize_offered(client, page)
        assert status_of(api_url, first["state"]) == "expired_or_invalid"
        assert not mcp_connected(api_url, _SERVER) and provider.token_requests == []

        # The user tries again: the page is not stuck on the first attempt, and the click starts a new one. The toast log
        # keeps each text once, so the second failure is told from the first by starting the log afresh.
        composer.watch_toasts(client, page)
        _click(page, _AUTHORIZE)
        second, retried_window = _window_the_page_opened(provider, asked_so_far=1)
        try:
            assert second["state"] != first["state"]
            assert _result_shown_by(retried_window)["status"] == 400
        finally:
            close_page_target(retried_window)
        _assert_failure_reported_and_authorize_offered(client, page)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_token_endpoint_nobody_answers_leaves_the_window_open_on_its_reason_and_the_page_reports_the_failure() -> None:
    api_url = get_e2e_api_url()
    with LoopbackOAuthProvider() as provider, _settings_page_of(provider, token_endpoint=unanswered_endpoint()) as (client, page):
        _click(page, _AUTHORIZE)
        request, window = _window_the_page_opened(provider, asked_so_far=0)
        try:
            shown = _result_shown_by(window)
            assert shown["status"] == 500 and shown["heading"] == ["Couldn't reach the service", "无法连接到服务"], shown
            assert scripts_of(shown) == [], "a failure page must not close its window"
            _assert_window_stays_open(window)
        finally:
            close_page_target(window)

        _assert_failure_reported_and_authorize_offered(client, page)
        assert status_of(api_url, request["state"]) == "expired_or_invalid"
        assert not mcp_connected(api_url, _SERVER) and provider.token_requests == []


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_redirect_through_the_web_uis_own_origin_closes_the_window_and_the_reopened_page_lists_the_server_connected() -> None:
    api_url = get_e2e_api_url()
    redirect_uri = f"{get_e2e_ui_url().rstrip('/')}{_CALLBACK_PATH}"
    with LoopbackOAuthProvider() as provider, _settings_page_of(provider) as (client, page):
        # The attempt a WebUI on its users' origin starts, and the window its page opens for it, with the user gesture a click gives.
        started = data_of(
            http_json(
                "POST",
                f"{api_url}{MCP_OAUTH}/start",
                {
                    "server_name": _SERVER,
                    "server_url": "https://mcp.example.com/mcp",
                    "authorization_endpoint": provider.authorization_endpoint,
                    "token_endpoint": provider.token_endpoint,
                    "client_id": _CLIENT_ID,
                    "scope": _SCOPE,
                    "redirect_uri": redirect_uri,
                },
            )
        )
        opened = evaluate_with_user_gesture(
            page, f"window.open({json.dumps(started['authorization_url'])}, '_blank', 'width=600,height=700') !== null"
        )
        assert opened is True, "Chrome did not open the authorization window"
        request, window = _window_the_page_opened(provider, asked_so_far=0)
        try:
            shown_urls = follow_until_closed(window, timeout_sec=_CLOSE_WAIT_SEC)
        finally:
            close_page_target(window)

        assert (request["state"], request["redirect_uri"]) == (started["state"], redirect_uri), request
        landed = urlsplit(shown_urls[-1])
        assert (landed.scheme, landed.netloc, landed.path) == tuple(urlsplit(redirect_uri)[:3]), shown_urls
        assert status_of(api_url, request["state"]) == "success"
        assert mcp_connected(api_url, _SERVER)
        [exchange] = provider.token_requests
        assert exchange["redirect_uri"] == redirect_uri, exchange

        # Settings opened afresh list the server as connected, without any click.
        reload_mcp_settings_page(client, page)
        dismiss_blocking_modals(client, page)
        _wait_for_row(client, page, _DISCONNECT, badge=True)
