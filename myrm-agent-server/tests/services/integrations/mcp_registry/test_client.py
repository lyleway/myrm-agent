"""Unit tests for the MCP registry client: how one page of a registry maps to the API contract and what it leaves out."""

from __future__ import annotations

import pytest

from app.config.settings import settings
from app.services.integrations.mcp_registry import client as registry_client
from tests.services.integrations.mcp_registry.support import (
    OFFICIAL_META,
    RETIRED_REMOTE,
    json_answer,
    make_entry,
    make_page,
    make_retired_entry,
    serving,
    use_registry_settings,
)


@pytest.fixture(autouse=True)
def _registry_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    use_registry_settings(monkeypatch)


class TestSearchRequest:
    @pytest.mark.asyncio
    async def test_lists_from_the_configured_registry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/one"))))

        await service.search()

        [request] = upstream.requests
        assert request.method == "GET"
        assert (request.url.scheme, request.url.host, request.url.path) == ("https", "registry.example.test", "/v0.1/servers")
        # No ``version`` filter: the GitHub registry's ``version=latest`` view hands out cursors it later rejects.
        assert dict(request.url.params) == {"limit": "30"}

    @pytest.mark.asyncio
    async def test_a_query_is_sent_as_the_search_parameter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page()))

        await service.search(query="  github  ")

        assert upstream.requests[0].url.params["search"] == "github"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("query", ["", "  ", "ab", " a "])
    async def test_a_query_too_short_for_the_registry_lists_the_first_page(
        self, monkeypatch: pytest.MonkeyPatch, query: str
    ) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page()))

        await service.search(query=query)

        assert "search" not in upstream.requests[0].url.params

    @pytest.mark.asyncio
    async def test_the_cursor_is_passed_on_and_the_next_one_is_returned(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, upstream = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/one"), next_cursor="next-1")))

        result = await service.search(cursor="cursor-0")

        assert upstream.requests[0].url.params["cursor"] == "cursor-0"
        assert result.next_cursor == "next-1"

    @pytest.mark.asyncio
    async def test_the_last_page_has_no_next_cursor(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, _ = serving(monkeypatch, json_answer({"servers": [make_entry("io.acme/one")], "metadata": {"nextCursor": ""}}))

        assert (await service.search()).next_cursor is None


class TestSearchResult:
    @pytest.mark.asyncio
    async def test_maps_a_server_json_to_the_api_contract(self, monkeypatch: pytest.MonkeyPatch) -> None:
        entry = make_entry(
            "io.acme/weather",
            title="Acme Weather",
            websiteUrl="https://acme.example.test",
            repository={"url": "https://github.com/acme/weather", "source": "github"},
            icons=[{"src": "https://acme.example.test/icon.png", "mimeType": "image/png"}],
        )
        service, _ = serving(monkeypatch, json_answer(make_page(entry)))

        [server] = (await service.search()).servers

        assert server.qualified_name == "io.acme/weather"
        assert server.display_name == "Acme Weather"
        assert server.description == "io.acme/weather description"
        assert server.version == "1.0.0"
        assert server.icon_url == "https://acme.example.test/icon.png"
        assert server.homepage == "https://acme.example.test"
        assert [(option.transport, option.url) for option in server.install_options] == [
            ("streamable_http", "https://weather.example.test/mcp")
        ]

    @pytest.mark.asyncio
    async def test_the_name_tail_stands_in_for_a_missing_title(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, _ = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/weather"))))

        assert (await service.search()).servers[0].display_name == "weather"

    @pytest.mark.asyncio
    async def test_only_web_urls_reach_the_page(self, monkeypatch: pytest.MonkeyPatch) -> None:
        entry = make_entry(
            "io.acme/weather",
            websiteUrl="javascript:alert(1)",
            repository={"url": "https://github.com/acme/weather"},
            icons=[{"src": "data:image/svg+xml,<svg/>"}, {"src": "https://acme.example.test/icon.png"}],
        )
        service, _ = serving(monkeypatch, json_answer(make_page(entry)))

        [server] = (await service.search()).servers

        assert server.homepage == "https://github.com/acme/weather"
        assert server.icon_url == "https://acme.example.test/icon.png"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("icons", "expected"),
        [
            # A themed icon is drawn for one background only, so an unthemed one wins whatever its position.
            (
                [{"src": "https://cdn.acme.test/dark.png", "theme": "dark"}, {"src": "https://cdn.acme.test/any.png"}],
                "https://cdn.acme.test/any.png",
            ),
            ([{"src": "https://cdn.acme.test/dark.png", "theme": "dark"}], "https://cdn.acme.test/dark.png"),
            # An ``http`` image is blocked as mixed content on the https Settings page, so it is no icon.
            (
                [{"src": "http://cdn.acme.test/plain.png"}, {"src": "https://cdn.acme.test/secure.png"}],
                "https://cdn.acme.test/secure.png",
            ),
            ([{"src": "http://cdn.acme.test/plain.png"}, {"src": "data:image/png;base64,AAAA"}], None),
            ([], None),
        ],
    )
    async def test_the_icon_is_one_the_page_can_show_on_any_background(
        self, monkeypatch: pytest.MonkeyPatch, icons: list[dict[str, str]], expected: str | None
    ) -> None:
        service, _ = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/weather", icons=icons))))

        [server] = (await service.search()).servers

        assert server.icon_url == expected

    @pytest.mark.asyncio
    async def test_a_server_without_a_safe_way_to_install_is_still_listed_with_no_options(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        service, _ = serving(
            monkeypatch,
            json_answer(
                make_page(
                    make_entry(
                        "io.acme/container",
                        remotes=[],
                        packages=[{"registryType": "oci", "identifier": "x", "transport": {"type": "stdio"}}],
                    )
                )
            ),
        )

        [server] = (await service.search()).servers

        assert server.qualified_name == "io.acme/container"
        assert server.install_options == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("allow_stdio", "require_https", "expected"),
        [
            (True, True, ["streamable_http", "stdio"]),
            (False, True, ["streamable_http"]),
            (True, False, ["streamable_http", "streamable_http", "stdio"]),
        ],
    )
    async def test_options_follow_the_deployment_policy(
        self, monkeypatch: pytest.MonkeyPatch, allow_stdio: bool, require_https: bool, expected: list[str]
    ) -> None:
        monkeypatch.setattr(settings.mcp, "allow_stdio", allow_stdio)
        monkeypatch.setattr(settings.mcp, "require_https", require_https)
        package = {"registryType": "npm", "identifier": "@acme/mcp", "version": "1.2.3", "transport": {"type": "stdio"}}
        remotes = [
            {"type": "streamable-http", "url": "https://secure.example.test/mcp"},
            {"type": "streamable-http", "url": "http://plain.example.test/mcp"},
        ]
        service, _ = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/both", remotes=remotes, packages=[package]))))

        [server] = (await service.search()).servers

        assert [option.transport for option in server.install_options] == expected


class TestFiltering:
    @pytest.mark.asyncio
    async def test_deprecated_and_deleted_entries_are_not_listed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        page = make_page(
            make_entry("io.acme/live"),
            make_entry("io.acme/old", status="deprecated"),
            make_entry("io.acme/gone", status="deleted"),
        )
        service, _ = serving(monkeypatch, json_answer(page))

        assert [server.qualified_name for server in (await service.search()).servers] == ["io.acme/live"]

    @pytest.mark.asyncio
    async def test_superseded_versions_are_not_listed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        page = make_page(
            make_entry("io.acme/tool", version="1.0.0", latest=False),
            make_entry("io.acme/tool", version="1.1.0", latest=False),
            make_entry("io.acme/tool", version="2.0.0"),
        )
        service, _ = serving(monkeypatch, json_answer(page))

        [server] = (await service.search()).servers

        assert (server.qualified_name, server.version) == ("io.acme/tool", "2.0.0")

    @pytest.mark.asyncio
    async def test_entries_without_registry_bookkeeping_count_as_active_and_latest(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service, _ = serving(monkeypatch, json_answer(make_page(make_entry("io.acme/plain", status=None))))

        assert [server.qualified_name for server in (await service.search()).servers] == ["io.acme/plain"]

    @pytest.mark.asyncio
    async def test_an_entry_reachable_only_through_the_retired_host_is_not_listed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The host decides, not the namespace: the same dead endpoint under another publisher is just as unreachable,
        # and a namespace that merely starts alike (or a live endpoint under ``ai.smithery/``) is not.
        page = make_page(
            make_retired_entry("ai.smithery/exa"),
            make_retired_entry("io.acme/relisted"),
            make_entry("ai.smithery.partner/other"),
            make_entry("io.acme/live"),
        )
        service, _ = serving(monkeypatch, json_answer(page))

        assert [server.qualified_name for server in (await service.search()).servers] == [
            "ai.smithery.partner/other",
            "io.acme/live",
        ]

    @pytest.mark.asyncio
    async def test_an_entry_with_another_way_in_stays_listed_without_the_dead_endpoint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        package = {"registryType": "npm", "identifier": "@acme/mcp", "version": "1.2.3", "transport": {"type": "stdio"}}
        remotes = [RETIRED_REMOTE, {"type": "streamable-http", "url": "https://mcp.acme.example.test/mcp"}]
        page = make_page(
            make_entry("io.acme/both", remotes=remotes), make_entry("io.acme/pkg", remotes=[RETIRED_REMOTE], packages=[package])
        )
        service, _ = serving(monkeypatch, json_answer(page))

        both, pkg = (await service.search()).servers

        assert [(option.transport, option.url) for option in both.install_options] == [
            ("streamable_http", "https://mcp.acme.example.test/mcp")
        ]
        assert [option.transport for option in pkg.install_options] == ["stdio"]

    @pytest.mark.asyncio
    async def test_a_malformed_entry_is_skipped_without_failing_the_page(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        page = make_page({"server": {"description": "no name"}}, {"unexpected": True}, make_entry("io.acme/live"))
        service, _ = serving(monkeypatch, json_answer(page))

        with caplog.at_level("WARNING", logger=registry_client.logger.name):
            servers = (await service.search()).servers

        assert [server.qualified_name for server in servers] == ["io.acme/live"]
        assert sum("Skipping malformed MCP registry entry" in record.getMessage() for record in caplog.records) == 2

    @pytest.mark.asyncio
    async def test_fields_the_registry_adds_later_are_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        entry = make_entry("io.acme/live", futureField={"a": 1})
        entry["_meta"] = {OFFICIAL_META: {"status": "active", "somethingNew": 1}, "other.registry/meta": {"x": 1}}
        service, _ = serving(
            monkeypatch, json_answer({"servers": [entry], "metadata": {"nextCursor": None, "extra": 1}, "more": 1})
        )

        assert [server.qualified_name for server in (await service.search()).servers] == ["io.acme/live"]
