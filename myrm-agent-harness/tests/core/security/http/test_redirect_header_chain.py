"""Credential headers across every hop of a redirect chain, in both redirect loops of secure_fetch.

A hop is judged against the hop before it, so a chain that leaves an origin loses its credentials at that hop and never
gets them back, however many hops follow and whatever the credential headers are called.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from myrm_agent_harness.core.security.http.redirect_guard import InsecureRedirectSecurityError
from myrm_agent_harness.core.security.http.secure_fetch import resolve_secure_http_target, secure_request

# Two names every list knows and two it does not: the filter must not depend on recognising the name.
_CREDENTIALS = {
    "Authorization": "Bearer s3cret",
    "X-Api-Key": "k-1",
    "X-Goog-Api-Key": "k-goog",
    "Ocp-Apim-Subscription-Key": "k-azure",
}
_REQUEST_HEADERS = {**_CREDENTIALS, "Accept": "application/json"}
_ALL = {name.lower() for name in _CREDENTIALS}

ChainRunner = Callable[[httpx.AsyncClient, str], Awaitable[None]]


async def _through_secure_request(client: httpx.AsyncClient, url: str) -> None:
    await secure_request(client, "GET", url, headers=dict(_REQUEST_HEADERS), enable_ssrf_shield=False)


async def _through_target_resolution(client: httpx.AsyncClient, url: str) -> None:
    await resolve_secure_http_target(client, url, headers=dict(_REQUEST_HEADERS), enable_ssrf_shield=False)


both_loops = pytest.mark.parametrize(
    "run",
    [_through_secure_request, _through_target_resolution],
    ids=["secure_request", "resolve_secure_http_target"],
)


def _chain_client(chain: list[str]) -> tuple[httpx.AsyncClient, list[httpx.Headers]]:
    """A client whose server redirects every hop but the last to the next URL of ``chain``.

    The list collects the headers each hop arrived with.
    """
    arrived: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hop = len(arrived)
        arrived.append(request.headers)
        if hop + 1 < len(chain):
            return httpx.Response(302, headers={"Location": chain[hop + 1]}, request=request)
        return httpx.Response(200, text="ok", request=request)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False), arrived


def _credentials_per_hop(arrived: list[httpx.Headers]) -> list[set[str]]:
    return [{name for name in _ALL if name in headers} for headers in arrived]


@both_loops
@pytest.mark.parametrize(
    ("chain", "expected"),
    [
        (["https://a.example/1", "https://a.example/2", "https://a.example/3"], [_ALL, _ALL, _ALL]),
        (["https://a.example/1", "https://b.example/2"], [_ALL, set()]),
        (["https://a.example/1", "https://a.example/2", "https://b.example/3"], [_ALL, _ALL, set()]),
        (["https://a.example/1", "https://b.example/2", "https://b.example/3"], [_ALL, set(), set()]),
        (["https://a.example/1", "https://b.example/2", "https://c.example/3"], [_ALL, set(), set()]),
        (["https://a.example/1", "https://b.example/2", "https://a.example/3"], [_ALL, set(), set()]),
        (["https://a.example/1", "https://a.example:8443/2"], [_ALL, set()]),
        (["http://a.example/1", "https://a.example/2"], [_ALL, set()]),
    ],
    ids=[
        "stays-on-one-origin",
        "leaves-at-the-first-hop",
        "leaves-at-the-second-hop",
        "stays-on-the-foreign-origin",
        "moves-on-to-a-third-origin",
        "comes-back-to-the-origin",
        "other-port",
        "http-to-https",
    ],
)
@pytest.mark.asyncio
async def test_credentials_stop_at_the_first_hop_that_leaves_the_origin(
    run: ChainRunner, chain: list[str], expected: list[set[str]]
) -> None:
    client, arrived = _chain_client(chain)
    async with client:
        await run(client, chain[0])
    assert _credentials_per_hop(arrived) == expected


@both_loops
@pytest.mark.asyncio
async def test_credential_free_headers_follow_every_hop(run: ChainRunner) -> None:
    chain = ["https://a.example/1", "https://b.example/2", "https://c.example/3"]
    client, arrived = _chain_client(chain)
    async with client:
        await run(client, chain[0])
    assert [headers["accept"] for headers in arrived] == ["application/json"] * 3


@both_loops
@pytest.mark.asyncio
async def test_a_downgrade_to_http_is_refused_before_anything_is_sent(run: ChainRunner) -> None:
    chain = ["https://a.example/1", "http://a.example/2"]
    client, arrived = _chain_client(chain)
    async with client:
        with pytest.raises(InsecureRedirectSecurityError):
            await run(client, chain[0])
    assert len(arrived) == 1


@pytest.mark.asyncio
async def test_the_target_of_a_pinned_chain_carries_no_credentials_and_names_the_final_host() -> None:
    chain = ["https://a.example/1", "https://b.example/2"]
    client, _ = _chain_client(chain)
    pinned = AsyncMock(
        side_effect=[("https://1.1.1.1/1", {"Host": "a.example"}), ("https://2.2.2.2/2", {"Host": "b.example"})]
    )
    with patch("myrm_agent_harness.core.security.http.secure_fetch.async_pin_url", new=pinned):
        async with client:
            target = await resolve_secure_http_target(client, chain[0], headers=dict(_REQUEST_HEADERS))
    assert target.headers == {"Accept": "application/json", "Host": "b.example"}
