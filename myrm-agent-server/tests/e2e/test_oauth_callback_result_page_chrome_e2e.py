"""Chrome E2E: every way an OAuth provider can send the user back lands on a result page that agrees with ``/status``.

Real business flow, no mock. The provider is a server on loopback (``tests/support/oauth_provider_standin.py``) that
redirects the browser and redeems codes the way a real one does, with PKCE; everything else is the product's own:

    the app starts an MCP authorization attempt (the call the Authorize button makes)
    -> the browser opens the authorization URL and the provider redirects it to the backend's callback
    -> the backend exchanges the code over HTTP and stores the token encrypted, and the browser shows "Authorization complete"
    -> ``/status/{state}`` reads success, the server is listed as connected, and refreshing the page exchanges nothing again

A refusal whose explanation carries markup ends on a page that shows it as text; a code the provider rejects and a token
endpoint nobody answers end on pages of their own; a redirect no attempt asked for (a Google state that was never issued)
ends on the expired page. Each of those ends the attempt: ``/status`` reads expired_or_invalid and no server is connected.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_oauth_callback_result_page_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

import os
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, http_json, open_mcp_page
from tests.support.oauth_provider_standin import LoopbackOAuthProvider

_MCP_OAUTH = "/api/v1/integrations/mcp/oauth"
_GOOGLE_OAUTH = "/api/v1/integrations/google-workspace/oauth"
_PAGE_WAIT_SEC = 60.0
_NAVIGATE_MS = 90_000
# The provider's own words reach the page through the query string: markup, and longer than the 300 characters the page shows.
_HOSTILE_EXPLANATION = '<img src=x onerror="window.__oauthProbe=1"> ' + "x" * 400
_SHOWN_EXPLANATION = _HOSTILE_EXPLANATION[:299] + "…"

_RESULT_PAGE_JS = """(() => {
  const heading = document.querySelector('main.card h1');
  const navigation = performance.getEntriesByType('navigation')[0];
  const detail = document.querySelector('.detail');
  return {
    ready: Boolean(heading) && Boolean(navigation),
    url: location.href,
    status: navigation ? navigation.responseStatus : null,
    fetched: navigation ? navigation.transferSize > 0 : false,
    heading: heading ? Array.from(heading.querySelectorAll('span'), (span) => span.textContent) : [],
    tone: document.querySelector('svg.icon')?.getAttribute('class') ?? null,
    detail: detail ? detail.textContent : null,
    detailElements: detail ? detail.querySelectorAll('*').length : 0,
    scripts: Array.from(document.scripts, (script) => script.textContent),
    handlerRan: window.__oauthProbe ?? null,
    styled: getComputedStyle(document.body).display === 'flex',
  };
})()"""


def _run_id() -> str:
    """The run's namespace, so parallel runs never share a token row."""
    return os.environ.get("MYRM_E2E_RUN_ID", "").strip() or f"oauth-{os.getpid()}"


def _unanswered_endpoint() -> str:
    """A token endpoint nobody listens on: the port was free a moment ago."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}/token"


def _data(envelope: object) -> dict[str, object]:
    assert isinstance(envelope, dict), envelope
    data = envelope.get("data")
    assert isinstance(data, dict), envelope
    return data


def _status_of(api_url: str, state: str, *, oauth: str = _MCP_OAUTH) -> object:
    return _data(http_json("GET", f"{api_url}{oauth}/status/{state}"))["status"]


def _connected(api_url: str, server_name: str) -> bool:
    return server_name in _data(http_json("GET", f"{api_url}{_MCP_OAUTH}/status"))


def _scripts(shown: dict[str, object]) -> list[str]:
    scripts = shown["scripts"]
    assert isinstance(scripts, list), shown
    return [str(script) for script in scripts]


@contextmanager
def _attempt(
    api_url: str, outcome: str, provider: LoopbackOAuthProvider, *, token_endpoint: str | None = None
) -> Iterator[tuple[str, str, str]]:
    """An authorization attempt started as the Authorize button starts one for an MCP server of this run.

    Yields the server's name, the attempt's state and its authorization URL; the server is disconnected afterwards, so
    the backend keeps no token of this run.
    """
    server_name = f"e2e-oauth-{_run_id()}-{outcome}"
    try:
        started = _data(
            http_json(
                "POST",
                f"{api_url}{_MCP_OAUTH}/start",
                body={
                    "server_name": server_name,
                    "server_url": "https://mcp.example.com/mcp",
                    "authorization_endpoint": provider.authorization_endpoint,
                    "token_endpoint": token_endpoint or provider.token_endpoint,
                    "client_id": "e2e-client",
                    "redirect_uri": f"{api_url}{_MCP_OAUTH}/callback",
                },
            )
        )
        yield server_name, str(started["state"]), str(started["authorization_url"])
    finally:
        http_json("DELETE", f"{api_url}{_MCP_OAUTH}/{server_name}")


def _read_after_navigating(client: ChromeMcpClient, page: McpPage, url: str) -> dict[str, object]:
    """Navigate to ``url`` and return what the result page it ends on shows, once it has rendered."""
    client.navigate(page, url, timeout_ms=_NAVIGATE_MS)
    deadline = time.monotonic() + _PAGE_WAIT_SEC
    state: object = None
    while time.monotonic() < deadline:
        state = client.evaluate(page, _RESULT_PAGE_JS, timeout_sec=15.0)
        if isinstance(state, dict) and state.get("ready") is True:
            return state
        time.sleep(1.0)
    pytest.fail(f"the callback never rendered a result page: {state}")


def _land_on(client: ChromeMcpClient, page: McpPage, api_url: str, url: str) -> dict[str, object]:
    """Open ``url`` as the second page of the tab and return the result page it ends on.

    The success page closes a tab it is the only history entry of (the tab the app opens for the redirect), and the
    test has to read the page, so the tab gets a first page, the status route, which the app polls anyway.
    """
    client.navigate(page, f"{api_url}{_MCP_OAUTH}/status", timeout_ms=_NAVIGATE_MS)
    return _read_after_navigating(client, page, url)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_granted_authorization_lands_on_the_success_page_and_a_refresh_exchanges_nothing_again() -> None:
    api_url = get_e2e_api_url()
    with (
        LoopbackOAuthProvider() as provider,
        _attempt(api_url, "granted", provider) as (server_name, state, authorization_url),
    ):
        assert _status_of(api_url, state) == "pending"
        with open_mcp_page("about:blank", timeout_ms=90_000) as (client, page):
            arrived = _land_on(client, page, api_url, authorization_url)
            callback = urlsplit(str(arrived["url"]))
            refreshed = _read_after_navigating(client, page, str(arrived["url"]))

        assert callback.path == f"{_MCP_OAUTH}/callback" and parse_qs(callback.query)["state"] == [state], arrived
        for shown in (arrived, refreshed):
            assert shown["status"] == 200 and shown["fetched"] is True, shown
            assert shown["heading"] == ["Authorization complete", "授权已完成"] and shown["tone"] == "icon ok", shown
            assert shown["styled"] is True and shown["detail"] is None, shown
            assert len(_scripts(shown)) == 1 and "window.close" in _scripts(shown)[0], shown
        assert _status_of(api_url, state) == "success"
        assert _connected(api_url, server_name)
        # The provider redeems a code once, and only with the verifier, client and redirect URI of the request it was
        # issued for: the first exchange succeeded, and the refresh did not make a second one.
        [exchange] = provider.token_requests
        assert parse_qs(callback.query)["code"] == [exchange["code"]]

    assert not _connected(api_url, server_name)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_refused_authorization_lands_on_a_page_that_shows_the_providers_words_as_text() -> None:
    api_url = get_e2e_api_url()
    with (
        LoopbackOAuthProvider(decision="deny", explanation=_HOSTILE_EXPLANATION) as provider,
        _attempt(api_url, "refused", provider) as (server_name, state, authorization_url),
        open_mcp_page("about:blank", timeout_ms=90_000) as (client, page),
    ):
        shown = _land_on(client, page, api_url, authorization_url)

        assert shown["status"] == 400 and shown["styled"] is True, shown
        assert shown["heading"] == ["Authorization was not completed", "授权未完成"] and shown["tone"] == "icon bad", shown
        assert shown["detail"] == _SHOWN_EXPLANATION and shown["detailElements"] == 0, shown
        assert shown["handlerRan"] is None and _scripts(shown) == [], shown
        assert _status_of(api_url, state) == "expired_or_invalid"
        assert not _connected(api_url, server_name)
        assert provider.token_requests == []


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_code_the_provider_rejects_lands_on_the_failed_page() -> None:
    api_url = get_e2e_api_url()
    with (
        LoopbackOAuthProvider() as provider,
        _attempt(api_url, "rejected", provider) as (server_name, state, _authorization_url),
        open_mcp_page("about:blank", timeout_ms=90_000) as (client, page),
    ):
        forged = f"{api_url}{_MCP_OAUTH}/callback?{urlencode({'code': 'nobody-issued-this', 'state': state})}"
        shown = _land_on(client, page, api_url, forged)

        assert shown["status"] == 400 and shown["styled"] is True, shown
        assert shown["heading"] == ["Couldn't finish connecting", "未能完成连接"] and shown["tone"] == "icon bad", shown
        assert shown["detail"] is None and _scripts(shown) == [], shown
        assert [exchange["code"] for exchange in provider.token_requests] == ["nobody-issued-this"]
        assert _status_of(api_url, state) == "expired_or_invalid"
        assert not _connected(api_url, server_name)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_token_endpoint_nobody_answers_lands_on_the_unreachable_page() -> None:
    api_url = get_e2e_api_url()
    with (
        LoopbackOAuthProvider() as provider,
        _attempt(api_url, "unreachable", provider, token_endpoint=_unanswered_endpoint()) as (
            server_name,
            state,
            authorization_url,
        ),
        open_mcp_page("about:blank", timeout_ms=90_000) as (client, page),
    ):
        shown = _land_on(client, page, api_url, authorization_url)

        assert shown["status"] == 500 and shown["styled"] is True, shown
        assert shown["heading"] == ["Couldn't reach the service", "无法连接到服务"] and shown["tone"] == "icon bad", shown
        assert shown["detail"] is None and _scripts(shown) == [], shown
        assert _status_of(api_url, state) == "expired_or_invalid"
        assert not _connected(api_url, server_name)
        assert provider.token_requests == []


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_google_redirect_no_attempt_asked_for_lands_on_the_expired_page() -> None:
    api_url = get_e2e_api_url()
    state = f"never-issued-{_run_id()}"
    redirect = f"{api_url}{_GOOGLE_OAUTH}/callback?{urlencode({'code': 'a-code', 'state': state})}"
    with open_mcp_page("about:blank", timeout_ms=90_000) as (client, page):
        shown = _land_on(client, page, api_url, redirect)

    assert shown["status"] == 400 and shown["styled"] is True, shown
    assert shown["heading"] == ["This authorization has expired", "授权已失效"] and shown["tone"] == "icon warn", shown
    assert shown["detail"] is None and _scripts(shown) == [], shown
    assert _status_of(api_url, state, oauth=_GOOGLE_OAUTH) == "expired_or_invalid"
