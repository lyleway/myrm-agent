"""Official MCP Registry client: request shape, response mapping, caching and failure handling."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

from app.services.integrations import mcp_registry
from app.services.integrations.mcp_registry import (
    MCPRegistryService,
    RegistrySearchResult,
    is_valid_server_name,
)

type _Handler = Callable[[httpx.Request], httpx.Response]

_SERVER = {
    "name": "io.github.acme/git",
    "title": "  Git Tools ",
    "description": "Git tools",
    "websiteUrl": "https://acme.dev/git",
    "icons": [
        {"src": "https://cdn.acme.dev/git-dark.png", "theme": "dark"},
        {"src": "https://cdn.acme.dev/git.png"},
    ],
    "remotes": [{"type": "streamable-http", "url": "https://mcp.acme.dev/git"}],
}


def _entry(**fields: object) -> dict[str, object]:
    return {"server": {**_SERVER, **fields}, "_meta": {}}


def _with_status(status: str, **fields: object) -> dict[str, object]:
    """An entry the registry has marked ``active``, ``deprecated`` or ``deleted``."""
    return {"server": {**_SERVER, **fields}, "_meta": {"io.modelcontextprotocol.registry/official": {"status": status}}}


def _page(*entries: dict[str, object], next_cursor: str | None = None) -> httpx.Response:
    metadata: dict[str, object] = {"count": len(entries)}
    if next_cursor is not None:
        metadata["nextCursor"] = next_cursor
    return httpx.Response(200, json={"servers": list(entries), "metadata": metadata})


class _Registry:
    """A service wired to a fake registry that records every request it receives."""

    def __init__(self, handler: _Handler) -> None:
        self.requests: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(record))
        self.service = MCPRegistryService()


@pytest.fixture
def registry() -> Iterator[Callable[[_Handler], _Registry]]:
    with ExitStack() as stack:

        def make(handler: _Handler) -> _Registry:
            fake = _Registry(handler)
            stack.enter_context(patch.object(fake.service, "_get_client", return_value=fake.client))
            return fake

        yield make


class TestSearch:
    async def test_browse_asks_for_the_latest_versions_and_maps_entries(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: _page(_entry(), next_cursor="io.github.acme/git:1.0.0"))

        result = await fake.service.search()

        (request,) = fake.requests
        assert request.url.path == "/v0.1/servers"
        assert dict(request.url.params) == {"version": "latest", "limit": "20"}
        assert result.next_cursor == "io.github.acme/git:1.0.0"
        (server,) = result.servers
        assert (server.qualified_name, server.display_name, server.description) == (
            "io.github.acme/git",
            "Git Tools",
            "Git tools",
        )
        assert server.icon_url == "https://cdn.acme.dev/git.png"
        assert server.homepage == "https://acme.dev/git"
        assert server.installable is True

    async def test_query_cursor_and_limit_are_forwarded(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: _page())

        result = await fake.service.search("github", cursor="abc", limit=7)

        assert dict(fake.requests[0].url.params) == {"version": "latest", "limit": "7", "search": "github", "cursor": "abc"}
        assert result == RegistrySearchResult(servers=(), next_cursor=None)

    async def test_last_page_has_no_cursor_even_when_the_registry_sends_an_empty_one(
        self, registry: Callable[[_Handler], _Registry]
    ) -> None:
        fake = registry(lambda _: _page(_entry(), next_cursor=""))

        assert (await fake.service.search()).next_cursor is None

    async def test_identical_searches_hit_the_registry_once(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: _page(_entry()))

        first = await fake.service.search("git")
        second = await fake.service.search("git")
        await fake.service.search("git", cursor="next")

        assert first is second
        assert len(fake.requests) == 2

    async def test_malformed_entry_is_skipped_without_losing_the_page(self, registry: Callable[[_Handler], _Registry]) -> None:
        broken: dict[str, object] = {"server": {"description": "no name"}}
        fake = registry(lambda _: _page(broken, _entry(), {"server": "not an object"}))

        result = await fake.service.search()

        assert [server.qualified_name for server in result.servers] == ["io.github.acme/git"]

    async def test_entry_without_a_runnable_remote_or_package_is_listed_but_not_installable(
        self, registry: Callable[[_Handler], _Registry]
    ) -> None:
        fake = registry(lambda _: _page(_entry(remotes=[], packages=[])))

        (server,) = (await fake.service.search()).servers

        assert server.installable is False

    async def test_entries_that_only_exist_on_a_retired_platform_are_left_out(
        self, registry: Callable[[_Handler], _Registry]
    ) -> None:
        retired = _entry(
            name="ai.smithery/acme-git",
            remotes=[{"type": "streamable-http", "url": "https://server.smithery.ai/@acme/git/mcp"}],
        )
        fake = registry(lambda _: _page(retired, _entry(), next_cursor="ai.smithery/acme-git:1.0.0"))

        result = await fake.service.search()

        assert [server.qualified_name for server in result.servers] == ["io.github.acme/git"]
        assert result.next_cursor == "ai.smithery/acme-git:1.0.0"

    async def test_entries_the_registry_no_longer_recommends_are_left_out(
        self, registry: Callable[[_Handler], _Registry]
    ) -> None:
        fake = registry(
            lambda _: _page(
                _with_status("deprecated", name="io.github.acme/old"),
                _with_status("deleted", name="io.github.acme/gone"),
                _with_status("archived", name="io.github.acme/unknown-state"),
                _with_status("active", name="io.github.acme/live"),
                _entry(name="io.github.acme/no-status"),
                next_cursor="io.github.acme/no-status:1.0.0",
            )
        )

        result = await fake.service.search()

        assert [server.qualified_name for server in result.servers] == ["io.github.acme/live", "io.github.acme/no-status"]
        assert result.next_cursor == "io.github.acme/no-status:1.0.0"

    async def test_display_name_homepage_and_icon_fall_back(self, registry: Callable[[_Handler], _Registry]) -> None:
        bare = _entry(
            name="com.acme/plain",
            title=None,
            websiteUrl=None,
            repository={"url": "https://github.com/acme/plain"},
            icons=[{"src": "http://insecure.example/i.png"}, {"src": "data:image/png;base64,AAAA"}],
        )
        bad_site = _entry(
            name="com.acme/odd", websiteUrl="javascript:alert(1)", repository={"url": "https://github.com/acme/odd"}
        )
        hostile = _entry(name="com.acme/hostile", websiteUrl="javascript:alert(1)", repository=None, icons=[])
        fake = registry(lambda _: _page(bare, bad_site, hostile))

        plain, odd, hidden = (await fake.service.search()).servers

        assert (plain.display_name, plain.homepage, plain.icon_url) == ("plain", "https://github.com/acme/plain", None)
        assert odd.homepage == "https://github.com/acme/odd"
        assert (hidden.homepage, hidden.icon_url) == (None, None)

    async def test_themed_icon_is_used_when_it_is_the_only_one(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: _page(_entry(icons=[{"src": "https://cdn.acme.dev/dark.png", "theme": "dark"}])))

        (server,) = (await fake.service.search()).servers

        assert server.icon_url == "https://cdn.acme.dev/dark.png"

    async def test_upstream_error_status_propagates_and_is_not_cached(self, registry: Callable[[_Handler], _Registry]) -> None:
        answers = iter([httpx.Response(503), _page(_entry())])
        fake = registry(lambda _: next(answers))

        with pytest.raises(httpx.HTTPStatusError):
            await fake.service.search()
        assert len((await fake.service.search()).servers) == 1
        assert len(fake.requests) == 2

    async def test_envelope_of_the_wrong_shape_fails_loudly(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: httpx.Response(200, json=["not", "an", "envelope"]))

        with pytest.raises(ValidationError):
            await fake.service.search()


class TestDetail:
    async def test_namespaced_name_travels_as_one_encoded_path_segment(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: httpx.Response(200, json=_entry()))

        detail = await fake.service.get_detail("io.github.acme/git")

        (request,) = fake.requests
        assert request.url.raw_path == b"/v0.1/servers/io.github.acme%2Fgit/versions/latest"
        assert detail.server.display_name == "Git Tools"
        assert detail.install is not None
        assert (detail.install.transport_type, detail.install.url) == ("streamable_http", "https://mcp.acme.dev/git")

    async def test_entry_this_app_cannot_run_has_no_install_plan(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: httpx.Response(200, json=_entry(remotes=[])))

        detail = await fake.service.get_detail("io.github.acme/git")

        assert detail.install is None
        assert detail.server.installable is False

    async def test_deprecated_entry_is_not_offered_for_install(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: httpx.Response(200, json=_with_status("deprecated")))

        detail = await fake.service.get_detail("io.github.acme/git")

        assert detail.install is None
        assert detail.server.installable is False

    async def test_detail_is_cached_per_name(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: httpx.Response(200, json=_entry()))

        first = await fake.service.get_detail("io.github.acme/git")
        second = await fake.service.get_detail("io.github.acme/git")

        assert first is second
        assert len(fake.requests) == 1

    async def test_unknown_server_surfaces_the_404(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: httpx.Response(404, json={"title": "Not Found"}))

        with pytest.raises(httpx.HTTPStatusError) as excinfo:
            await fake.service.get_detail("io.github.acme/missing")

        assert excinfo.value.response.status_code == 404


class TestCache:
    async def test_entries_expire_after_the_ttl(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: _page(_entry()))
        clock = {"now": 1000.0}

        # Only this module's clock is replaced; patching ``time.monotonic`` itself would freeze the event loop.
        with patch.object(mcp_registry, "time", SimpleNamespace(monotonic=lambda: clock["now"])):
            await fake.service.search()
            clock["now"] += mcp_registry.CACHE_TTL_SECONDS - 1
            await fake.service.search()
            assert len(fake.requests) == 1
            clock["now"] += 2
            await fake.service.search()

        assert len(fake.requests) == 2

    async def test_least_recently_used_entry_is_evicted_first(self, registry: Callable[[_Handler], _Registry]) -> None:
        fake = registry(lambda _: _page(_entry()))

        with patch.object(mcp_registry, "CACHE_MAX_ENTRIES", 2):
            await fake.service.search("aaa")
            await fake.service.search("bbb")
            await fake.service.search("aaa")  # a hit refreshes "aaa", so "bbb" is now the oldest
            await fake.service.search("ccc")  # evicts "bbb"
            before = len(fake.requests)
            await fake.service.search("aaa")
            assert len(fake.requests) == before
            await fake.service.search("bbb")

        assert len(fake.requests) == before + 1


async def test_client_is_reused_until_it_is_closed() -> None:
    service = MCPRegistryService()
    first = service._get_client()

    assert service._get_client() is first
    await service.close()
    second = service._get_client()
    assert second is not first
    await service.close()


@pytest.mark.parametrize(
    ("name", "valid"),
    [
        ("io.github.acme/git", True),
        ("ai.autorfp/mcp", True),
        ("com.acme/plain_name-1.0", True),
        ("no-slash", False),
        ("a/b/c", False),
        ("../etc/passwd", False),
        ("io.github.acme/git ", False),
        ("io.github.acme/", False),
        ("/git", False),
        ("a" * 190 + "/" + "b" * 20, False),
    ],
)
def test_server_name_validation_follows_the_registry_schema(name: str, valid: bool) -> None:
    assert is_valid_server_name(name) is valid
