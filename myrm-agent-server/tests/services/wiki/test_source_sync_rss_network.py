"""The address guard around the RSS wiki source sync's fetches: what it refuses, what an operator may allow, what it caps.

The origin is a real loopback port, so a request that was made, or never made, is read from the origin's own hit log.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest

from app.services.wiki.source_sync import rss
from tests.support.loopback_origin import LoopbackOrigin, page, redirect
from tests.support.rss_sync import UNREACHABLE, published_content, rss_item, sync_urls


@pytest.fixture
def origin() -> Iterator[LoopbackOrigin]:
    server = LoopbackOrigin()
    yield server
    server.close()


@pytest.fixture(autouse=True)
def _public_addresses_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYRM_ENABLE_SSRF_SHIELD", "true")
    monkeypatch.delenv("MYRM_ALLOWED_INTERNAL_HOSTS", raising=False)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "2130706433"])
@pytest.mark.asyncio
async def test_a_feed_on_an_internal_address_is_refused_and_never_requested(origin: LoopbackOrigin, host: str) -> None:
    origin.routes["/feed"] = page(rss_item("secret"), "application/rss+xml")
    url = origin.url("/feed", host=host)

    result, publish = await sync_urls([url])

    assert (result.failed, result.published) == (1, 0)
    assert result.errors == [f"{url}: {UNREACHABLE}"]
    assert origin.hits == []
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_refused_feed_and_a_dead_one_fail_with_the_same_text(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{probe.getsockname()[1]}/feed"
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")

    allowed_but_dead, _ = await sync_urls([dead])
    monkeypatch.delenv("MYRM_ALLOWED_INTERNAL_HOSTS")
    refused, _ = await sync_urls([dead])

    assert [error.split(": ", 1)[1] for error in allowed_but_dead.errors] == [UNREACHABLE]
    assert [error.split(": ", 1)[1] for error in refused.errors] == [UNREACHABLE]


@pytest.mark.asyncio
async def test_a_feed_on_a_host_the_operator_allows_is_published(origin: LoopbackOrigin, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")
    origin.routes["/feed"] = page(rss_item("<p>Hello</p>"), "application/rss+xml")

    result, publish = await sync_urls([origin.url("/feed")])

    assert (result.published, result.failed) == (1, 0)
    assert "# T\n\nHello\n" in published_content(publish)


@pytest.mark.asyncio
async def test_a_redirect_to_an_internal_host_is_refused(origin: LoopbackOrigin, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")
    origin.routes["/feed"] = redirect(origin.url("/secret", host="[::ffff:127.0.0.1]"))
    origin.routes["/secret"] = page(rss_item("secret"))
    url = origin.url("/feed")

    result, _ = await sync_urls([url])

    assert result.errors == [f"{url}: {UNREACHABLE}"]
    assert origin.hits == ["/feed"]


@pytest.mark.asyncio
async def test_a_feed_past_the_size_cap_fails_instead_of_publishing_part_of_it(
    origin: LoopbackOrigin, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")
    monkeypatch.setattr(rss, "_MAX_FEED_BYTES", 1024)
    origin.routes["/feed"] = page(rss_item("x" * 2048), "application/rss+xml")
    url = origin.url("/feed")

    result, publish = await sync_urls([url])

    assert (result.published, result.failed) == (0, 1)
    assert result.errors == [f"{url}: the response is too large"]
    publish.assert_not_awaited()
