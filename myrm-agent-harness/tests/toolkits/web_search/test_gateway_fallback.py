"""A search routed through the tool gateway falls back to the user's own provider key only for the failures that key avoids.

The reading is the gateway failure's own text and status, not the sentence the model is told: the sentence is worded for
the model and may drop the words the fallback looks for. The direct request is one of the configured attempts, so the
last attempt has none left. The real retry loop runs against a fake network that answers the gateway host and the
provider's own host differently; only the provider's HTTP round trip is faked.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping

import httpx
import pytest

from myrm_agent_harness.core.config.gateway import ToolGatewayConfig
from myrm_agent_harness.toolkits.web_search.core.error_handling import is_gateway_fallback_failure
from myrm_agent_harness.toolkits.web_search.core.exceptions import ErrorContext, SearchAPIError, SearchFailureKind
from myrm_agent_harness.toolkits.web_search.providers import rest_search
from myrm_agent_harness.toolkits.web_search.providers.rest_search import RestSearch, SearchHTTPError
from myrm_agent_harness.toolkits.web_search.providers.search_adapters import SearchRequest
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig, WebSearcher

_GATEWAY_HOST = "gw.example"
_OWN_HOST = "api.tavily.com"
_GATEWAY = ToolGatewayConfig(use_gateway=True, gateway_url=f"https://{_GATEWAY_HOST}/relay", auth_token="gw-token")
_OWN_ANSWER = {"results": [{"title": "Own", "url": "https://example.com/own", "content": "served with the user's key"}]}


def _chained(wrapper: Exception, cause: Exception) -> Exception:
    """A failure raised ``from`` a transport error, the way the search client wraps one."""
    wrapper.__cause__ = cause
    return wrapper


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(SearchHTTPError("tavily", 402, "insufficient credits"), id="402_insufficient_credits"),
        pytest.param(SearchHTTPError("tavily", 402, "Payment Required"), id="402_payment_required"),
        pytest.param(SearchHTTPError("tavily", 502, "Bad Gateway"), id="502"),
        pytest.param(SearchHTTPError("tavily", 503, ""), id="503"),
        pytest.param(SearchHTTPError("tavily", 504, ""), id="504"),
        pytest.param(
            _chained(ConnectionError("tavily search connection failed"), httpx.ConnectError("refused")),
            id="connect_error_before_send",
        ),
        pytest.param(
            _chained(TimeoutError("tavily search request timed out"), httpx.ConnectTimeout("")),
            id="connect_timeout_before_send",
        ),
        # The status says whether the gateway answered; the words of the answer do not matter.
        pytest.param(SearchHTTPError("tavily", 402, "Invalid API key"), id="402_invalid_key_wording"),
        pytest.param(
            SearchHTTPError("tavily", 502, "This request exceeds your plan's set usage limit"),
            id="502_plan_limit_wording",
        ),
        pytest.param(
            SearchAPIError("Search request failed: Bad Gateway", ErrorContext(status_code=502)), id="wrapped_502"
        ),
    ],
)
def test_a_failure_the_gateway_billed_nothing_for_falls_back_to_the_users_key(error: Exception) -> None:
    assert is_gateway_fallback_failure(error) is True


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(SearchHTTPError("tavily", 401, "Unauthorized"), id="401"),
        pytest.param(SearchHTTPError("tavily", 403, "upstream timeout"), id="403_naming_a_timeout"),
        pytest.param(SearchHTTPError("tavily", 429, "502 Too Many Requests"), id="429_naming_a_gateway_error"),
        pytest.param(SearchHTTPError("tavily", 400, "Bad request"), id="400"),
        pytest.param(SearchHTTPError("tavily", 404, "Not Found"), id="404"),
        pytest.param(SearchHTTPError("tavily", 422, "Unable to validate"), id="422"),
        pytest.param(SearchHTTPError("tavily", 500, "upstream timeout"), id="500_upstream_timeout"),
        pytest.param(TimeoutError(), id="slower_than_the_client_waits"),
        pytest.param(TimeoutError("tavily search request timed out"), id="timed_out"),
        pytest.param(
            _chained(TimeoutError("tavily search request timed out"), httpx.ReadTimeout("")),
            id="read_timeout_after_send",
        ),
        pytest.param(
            _chained(ConnectionError("tavily search connection failed"), httpx.ReadError("dropped")),
            id="connection_dropped_after_send",
        ),
        pytest.param(ConnectionError("tavily search connection failed: ConnectError: refused"), id="unchained_refused"),
        pytest.param(RuntimeError("unexpected search failure"), id="unrelated_error"),
        pytest.param(
            SearchAPIError("Search request failed: Unauthorized", ErrorContext(status_code=401)), id="wrapped_401"
        ),
    ],
)
def test_a_failure_the_gateway_may_have_billed_stays_with_the_gateway_answer(error: Exception) -> None:
    assert is_gateway_fallback_failure(error) is False


def _searcher(search_max_retries: int = 2) -> WebSearcher:
    return WebSearcher(
        SearchServiceConfig(
            search_service="tavily",
            api_key="own-key",
            gateway_config=_GATEWAY,
            search_max_retries=search_max_retries,
            retry_backoff_base_seconds=0.0,
            retry_backoff_max_seconds=0.0,
        )
    )


def _network(
    monkeypatch: pytest.MonkeyPatch, gateway_answer: Callable[[httpx.Request], httpx.Response]
) -> dict[str, int]:
    """Fake network: the gateway host answers with ``gateway_answer``, the provider's own host serves; returns the request count per host."""
    asked: dict[str, int] = {}

    def answer(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        asked[host] = asked.get(host, 0) + 1
        if host == _GATEWAY_HOST:
            return gateway_answer(request)
        return httpx.Response(200, json=_OWN_ANSWER, request=request)

    def client_with_fake_network(*, timeout: float, follow_redirects: bool) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(answer), timeout=timeout, follow_redirects=follow_redirects
        )

    monkeypatch.setattr(rest_search, "create_httpx_client", client_with_fake_network)
    return asked


def _gateway_says(status: int, text: str) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(status, text=text, request=request)


def _gateway_drops_then_says(drops: int, status: int, text: str) -> Callable[[httpx.Request], httpx.Response]:
    """The gateway drops the connection after the request was sent ``drops`` times, then answers.

    A drop after the send proves nothing about billing, so the loop retries it on the gateway rather than bypassing it.
    """
    dropped = 0

    def answer(request: httpx.Request) -> httpx.Response:
        nonlocal dropped
        if dropped < drops:
            dropped += 1
            raise httpx.ReadError("connection dropped", request=request)
        return httpx.Response(status, text=text, request=request)

    return answer


@pytest.mark.parametrize(
    ("status", "text"),
    [
        pytest.param(402, "insufficient credits", id="402_insufficient_credits"),
        pytest.param(402, "Payment Required", id="402_payment_required"),
        pytest.param(502, "Bad Gateway", id="502"),
        pytest.param(502, "This request exceeds your plan's set usage limit", id="502_plan_limit_wording"),
    ],
)
async def test_a_gateway_that_fails_is_replaced_by_one_direct_request_with_the_users_key(
    status: int, text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _network(monkeypatch, _gateway_says(status, text))

    results = await _searcher().search("q", 5)

    assert [result.link for result in results] == ["https://example.com/own"]
    assert asked == {_GATEWAY_HOST: 1, _OWN_HOST: 1}


async def test_a_gateway_slower_than_the_client_waits_is_never_repeated_over_the_users_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``asyncio.wait_for`` raises a bare ``TimeoutError`` with no text. The gateway may still bill that search, so the
    user's key takes none of the attempts."""
    asked = _network(monkeypatch, _gateway_says(200, "unreachable"))
    send = RestSearch._send
    gateway_attempts = 0

    async def send_or_time_out(self: RestSearch, request: SearchRequest) -> Mapping[str, object]:
        nonlocal gateway_attempts
        if self.api_base is not None and _GATEWAY_HOST in self.api_base:
            gateway_attempts += 1
            raise TimeoutError
        return await send(self, request)

    monkeypatch.setattr(RestSearch, "_send", send_or_time_out)

    with pytest.raises(SearchAPIError):
        await _searcher().search("q", 5)

    assert (gateway_attempts, asked) == (3, {})


@pytest.mark.parametrize(
    ("status", "text"),
    [pytest.param(401, "Unauthorized", id="401"), pytest.param(400, "Bad request", id="400")],
)
async def test_an_answer_the_users_key_would_not_change_ends_the_search_at_the_gateway(
    status: int, text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _network(monkeypatch, _gateway_says(status, text))

    with pytest.raises(SearchAPIError):
        await _searcher().search("q", 5)

    assert asked == {_GATEWAY_HOST: 1}


async def test_a_gateway_that_refuses_the_connection_is_replaced_by_the_users_key_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused connection means the request never left, so the gateway billed nothing."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    asked = _network(monkeypatch, refuse)

    results = await _searcher().search("q", 5)

    assert [result.link for result in results] == ["https://example.com/own"]
    assert asked == {_GATEWAY_HOST: 1, _OWN_HOST: 1}


async def test_a_gateway_failure_after_earlier_retries_is_replaced_while_an_attempt_remains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _network(monkeypatch, _gateway_drops_then_says(1, 502, "Bad Gateway"))

    results = await _searcher().search("q", 5)

    assert [result.link for result in results] == ["https://example.com/own"]
    assert asked == {_GATEWAY_HOST: 2, _OWN_HOST: 1}


@pytest.mark.parametrize(
    ("search_max_retries", "drops"),
    [pytest.param(0, 0, id="no_retries_configured"), pytest.param(2, 2, id="after_two_drops")],
)
async def test_a_gateway_failure_on_the_last_attempt_is_reported_as_it_is(
    search_max_retries: int, drops: int, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The direct request would be an attempt beyond the configured ones, so the gateway's own failure is the answer."""
    asked = _network(monkeypatch, _gateway_drops_then_says(drops, 502, "Bad Gateway"))

    with (
        caplog.at_level(logging.WARNING, logger="myrm_agent_harness.toolkits.web_search.providers.web_searcher"),
        pytest.raises(SearchAPIError) as raised,
    ):
        await _searcher(search_max_retries).search("q", 5)

    context = raised.value.context
    assert (context.status_code, context.kind) == (502, SearchFailureKind.TRANSIENT)
    assert str(raised.value).startswith("Search request failed: ")
    assert asked == {_GATEWAY_HOST: drops + 1}
    assert "falling back" not in caplog.text
