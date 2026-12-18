"""Unit tests for how the MCP registry client talks to an upstream: paging, caching and error mapping."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.config.settings import settings
from app.services.integrations import mcp_registry
from app.services.integrations.mcp_registry import MCPRegistryError
from tests.services.integrations.mcp_registry_support import (
    json_answer,
    make_entry,
    make_page,
    serving,
    use_registry_settings,
)


@pytest.fixture(autouse=True)
def _registry_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    use_registry_settings(monkeypatch)


class TestPaging:
    @pytest.mark.asyncio
    async def test_a_page_with_enough_servers_is_one_request(self, monkeypatch: pytest.MonkeyPatch) -> None:
        entries = [make_entry(f"io.acme/s{index}") for index in range(mcp_registry.MIN_PAGE_SERVERS)]
        service, upstream = serving(monkeypatch, json_answer(make_page(*entries, next_cursor="c1")))

        result = await service.search()

        assert len(result.servers) == mcp_registry.MIN_PAGE_SERVERS
        assert result.next_cursor == "c1"
        assert len(upstream.requests) == 1

    @pytest.mark.asyncio
    async def test_reads_on_until_there_are_enough_servers_to_show(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mcp_registry, "MIN_PAGE_SERVERS", 3)
        pages = {
            None: make_page(
                make_entry("io.acme/a"), make_entry("io.acme/a", latest=False), make_entry("ai.smithery/x"), next_cursor="c1"
            ),
            "c1": make_page(make_entry("io.acme/b"), make_entry("io.acme/old", status="deprecated"), next_cursor="c2"),
            "c2": make_page(make_entry("io.acme/c"), make_entry("io.acme/d"), next_cursor="c3"),
        }
        service, upstream = serving(
            monkeypatch, lambda request: httpx.Response(200, json=pages[request.url.params.get("cursor")])
        )

        result = await service.search()

        # A page read is taken whole, so the cursor that comes back continues right after the last server shown.
        assert [server.qualified_name for server in result.servers] == ["io.acme/a", "io.acme/b", "io.acme/c", "io.acme/d"]
        assert result.next_cursor == "c3"
        assert [request.url.params.get("cursor") for request in upstream.requests] == [None, "c1", "c2"]

    @pytest.mark.asyncio
    async def test_gives_up_after_a_bounded_number_of_pages_and_hands_back_the_cursor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("ai.smithery/a"), next_cursor="more")))

        result = await service.search()

        assert result.servers == []
        assert result.next_cursor == "more"
        assert len(upstream.requests) == mcp_registry.MAX_UPSTREAM_PAGES

    @pytest.mark.asyncio
    async def test_stops_at_the_last_page_even_when_nothing_is_listable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("ai.smithery/a"))))

        result = await service.search()

        assert (result.servers, result.next_cursor, len(upstream.requests)) == ([], None, 1)


class TestCache:
    @pytest.mark.asyncio
    async def test_an_identical_search_is_answered_from_the_cache(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/one"))))

        first = await service.search(query="acme")
        second = await service.search(query=" acme ")

        assert second is first
        assert len(upstream.requests) == 1

    @pytest.mark.asyncio
    async def test_a_different_query_cursor_or_registry_is_a_different_entry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/one"))))

        await service.search(query="acme")
        await service.search(query="other")
        await service.search(query="acme", cursor="c1")
        monkeypatch.setattr(settings.mcp, "registry_url", "https://other.example.test")
        await service.search(query="acme")

        assert len(upstream.requests) == 4
        assert upstream.requests[-1].url.host == "other.example.test"

    @pytest.mark.asyncio
    async def test_a_short_query_shares_the_entry_of_the_unfiltered_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/one"))))

        await service.search(query="")
        await service.search(query="ab")

        assert len(upstream.requests) == 1

    @pytest.mark.asyncio
    async def test_an_entry_expires(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/one"))))
        now = [1000.0]
        # Only this module's clock: the event loop reads the real ``time.monotonic``.
        monkeypatch.setattr(mcp_registry, "time", SimpleNamespace(monotonic=lambda: now[0]))

        await service.search(query="acme")
        now[0] += mcp_registry.CACHE_TTL_SECONDS - 1
        await service.search(query="acme")
        now[0] += 2
        await service.search(query="acme")

        assert len(upstream.requests) == 2

    @pytest.mark.asyncio
    async def test_the_cache_is_bounded_and_drops_the_least_recently_used_entry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/one"))))
        monkeypatch.setattr(mcp_registry, "CACHE_MAX_ENTRIES", 2)

        await service.search(query="aaa")
        await service.search(query="bbb")
        await service.search(query="aaa")  # touches "aaa": "bbb" is now the oldest
        await service.search(query="ccc")  # evicts "bbb"
        await service.search(query="aaa")
        await service.search(query="bbb")

        assert [request.url.params.get("search") for request in upstream.requests] == ["aaa", "bbb", "ccc", "bbb"]

    @pytest.mark.asyncio
    async def test_a_failure_is_not_cached(self, monkeypatch: pytest.MonkeyPatch) -> None:
        answers = iter([httpx.Response(503), httpx.Response(200, json=make_page(make_entry("io.acme/one")))])
        service, upstream = serving(monkeypatch, lambda _request: next(answers))

        with pytest.raises(MCPRegistryError):
            await service.search(query="acme")
        result = await service.search(query="acme")

        assert [server.qualified_name for server in result.servers] == ["io.acme/one"]
        assert len(upstream.requests) == 2


class TestErrors:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [404, 422, 429, 500, 503])
    async def test_an_http_error_status_is_reported_with_its_code(self, monkeypatch: pytest.MonkeyPatch, status: int) -> None:
        service, _ = serving(monkeypatch, lambda _request: httpx.Response(status, text="boom"))

        with pytest.raises(MCPRegistryError, match=f"registry answered HTTP {status}"):
            await service.search()

    @pytest.mark.asyncio
    async def test_a_transport_failure_is_reported_by_its_kind(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("timed out", request=request)

        service, _ = serving(monkeypatch, refuse)

        with pytest.raises(MCPRegistryError, match=r"registry request failed \(ConnectTimeout\)"):
            await service.search()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "response",
        [
            pytest.param(httpx.Response(200, text="<html>not json</html>"), id="not-json"),
            pytest.param(httpx.Response(200, json=[]), id="json-array"),
            pytest.param(httpx.Response(200, json={"servers": "nope"}), id="servers-not-a-list"),
            pytest.param(httpx.Response(200, json={"servers": [], "metadata": []}), id="metadata-not-an-object"),
        ],
    )
    async def test_an_answer_that_is_not_a_page_is_reported(
        self, monkeypatch: pytest.MonkeyPatch, response: httpx.Response
    ) -> None:
        service, _ = serving(monkeypatch, lambda _request: response)

        with pytest.raises(MCPRegistryError, match="registry returned an unexpected answer"):
            await service.search()

    @pytest.mark.asyncio
    async def test_an_unusable_registry_url_is_a_registry_error_not_a_crash(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def reject(_request: httpx.Request) -> httpx.Response:
            raise httpx.InvalidURL("Invalid non-printable ASCII character in URL")

        service, _ = serving(monkeypatch, reject)

        with pytest.raises(MCPRegistryError, match=r"registry request failed \(InvalidURL\)"):
            await service.search()
