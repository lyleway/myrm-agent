"""Tests for ``FetchEngine._try_fetch_and_process`` result handling."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine
from myrm_agent_harness.toolkits.web_fetch.fetchers.protocols import (
    FetcherType,
    FetchResult,
)
from tests.toolkits.web_fetch._degradation_support import (
    RICH_HTML,
    http_result,
    make_document,
    pipeline_double,
    stub_fetchers,
)

# An essay laid out with a table and a font tag: no <p>, <article>, <main>, <section> or <div class> anywhere.
_MARKUP_POOR_ESSAY = (
    "<html><head><title>How to Do Great Work</title></head>"
    '<body bgcolor="#ffffff"><table border="0"><tr><td width="435"><font size="2" face="verdana">'
    + "The best work is done by people who care about the problem more than about what others will think. <br /><br />"
    * 25
    + "</font></td></tr></table></body></html>"
)


class TestTryFetchAndProcess:
    @pytest.mark.asyncio
    async def test_http_304_not_modified(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result("", status=304)

        doc, degradable, result = await engine._try_fetch_and_process(
            "http://example.com/page", FetcherType.HTTP, etag="abc"
        )

        assert doc is None
        assert degradable is False
        assert result is not None and result.status_code == 304
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_http_4xx_non_degradable_aborts(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result("", status=404)

        doc, degradable, result = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert doc is None
        assert degradable is False
        assert result is None
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_http_401_is_remembered_as_needing_login(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result("", status=401)

        doc, degradable, result = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert (doc, degradable, result) == (None, False, None)
        assert engine.get_failure_reason("http://example.com/page") == ("needs_login", "HTTP 401")
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_redirect_to_a_sign_in_page_ends_the_crawl_before_the_pipeline(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = FetchResult(
            html=RICH_HTML, url="http://example.com/login?next=%2Fpage", status_code=200
        )

        doc, degradable, result = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert (doc, degradable, result) == (None, False, None)
        assert engine.get_failure_reason("http://example.com/page") == (
            "needs_login",
            "Redirected to a sign-in page (/login)",
        )
        pipeline_double(engine).aprocess.assert_not_awaited()
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_log_of_a_sign_in_wall_shows_the_whole_landing_path_and_no_query(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A hit is audited from this line, so a long landing path must not be cut before its sign-in segment."""
        engine = FetchEngine()
        http = stub_fetchers(engine)
        landing = "http://accounts.example.com/customers/enterprise/regional-accounts/portal/login"
        http.fetch.return_value = FetchResult(
            html=RICH_HTML, url=f"{landing}?next=%2Fpage&token=s3cr3t", status_code=200
        )

        with caplog.at_level(logging.INFO):
            await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert f"Sign-in wall [login]: {landing}" in caplog.text
        assert "s3cr3t" not in caplog.text and "next=" not in caplog.text
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_a_request_for_the_sign_in_page_itself_is_read_like_any_page(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = FetchResult(html=RICH_HTML, url="http://example.com/login", status_code=200)
        pipeline_double(engine).aprocess.return_value = make_document("sign-in form")

        doc, degradable, _ = await engine._try_fetch_and_process("http://example.com/login", FetcherType.HTTP)

        assert doc is not None
        assert degradable is True
        assert engine.get_failure_reason("http://example.com/login") is None
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_http_empty_shell_degrades(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result("<html><head></head></html>")

        doc, degradable, _ = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert doc is None
        assert degradable is True
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_page_without_the_usual_body_markup_is_read(self) -> None:
        engine = FetchEngine()
        served = AsyncMock(return_value=http_result(_MARKUP_POOR_ESSAY))

        with patch.object(engine._http_fetcher, "fetch", served):
            doc, degradable, result = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert doc is not None
        assert "The best work is done by people" in doc.page_content
        assert degradable is True
        assert result is not None
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_page_the_pipeline_reads_nothing_from_is_recorded_as_needing_javascript(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result(RICH_HTML)
        pipeline_double(engine).aprocess.return_value = None

        doc, degradable, _ = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert doc is None
        assert degradable is True
        assert engine.get_failure_reason("http://example.com/page") == (
            "needs_javascript",
            "L1 HTTP returned empty shell",
        )
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_fetcher_none_result(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = None

        doc, degradable, result = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert doc is None
        assert degradable is True
        assert result is None
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_binary_body_routed(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = FetchResult(
            html=RICH_HTML,
            url="http://example.com/img.png",
            raw_body=b"\x89PNG\r\n",
            headers={"content-type": "image/png"},
        )
        with patch(
            "myrm_agent_harness.toolkits.web_fetch.processing.binary_router.route_binary_content",
            new=AsyncMock(return_value=make_document("binary")),
        ):
            doc, degradable, result = await engine._try_fetch_and_process(
                "http://example.com/img.png", FetcherType.HTTP
            )

            assert doc is not None
            assert doc.page_content == "binary"
            assert degradable is False
            assert result is not None
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_weixin_url_parsed_fastpath(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result(RICH_HTML)
        url = "https://mp.weixin.qq.com/s/abc123"
        with patch(
            "myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor.parse_weixin_article_html",
            new=lambda html, url=None: make_document("weixin"),
        ):
            doc, degradable, _ = await engine._try_fetch_and_process(url, FetcherType.HTTP)

            assert doc is not None
            assert doc.page_content == "weixin"
            assert degradable is False
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_weixin_without_js_content_degrades(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result("<html>shell</html>")
        url = "https://mp.weixin.qq.com/s/abc123"
        with (
            patch(
                "myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor.parse_weixin_article_html",
                new=lambda html, url=None: None,
            ),
            patch(
                "myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor.has_weixin_js_content",
                new=lambda html: False,
            ),
        ):
            doc, degradable, _ = await engine._try_fetch_and_process(url, FetcherType.HTTP)

            assert doc is None
            assert degradable is True
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_antibot_detected_degrades(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result(RICH_HTML, status=503)
        with patch(
            "myrm_agent_harness.toolkits.web_fetch.engine.fetch_mixin.classify_block",
            new=lambda status, html, **kwargs: ("blocked", "challenge"),
        ):
            doc, degradable, result = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

            assert doc is None
            assert degradable is True
            assert result is None
        await engine.shutdown()

    @pytest.mark.asyncio
    async def test_pipeline_doc_is_returned(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result(RICH_HTML)
        converted = make_document("converted content")
        pipeline_double(engine).aprocess.return_value = converted

        doc, degradable, result = await engine._try_fetch_and_process("http://example.com/page", FetcherType.HTTP)

        assert doc is converted
        assert degradable is True
        assert result is not None
        await engine.shutdown()


class TestFetchMixinRemaining:
    @pytest.mark.asyncio
    async def test_weixin_with_js_content_continues_generic(self) -> None:
        engine = FetchEngine()
        http = stub_fetchers(engine)
        http.fetch.return_value = http_result(RICH_HTML)
        pipeline_double(engine).aprocess.return_value = make_document("generic")
        with (
            patch(
                "myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor.parse_weixin_article_html",
                new=lambda html, url=None: None,
            ),
            patch(
                "myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor.has_weixin_js_content",
                new=lambda html: True,
            ),
        ):
            doc, degradable, _result = await engine._try_fetch_and_process(
                "https://mp.weixin.qq.com/s/abc123", FetcherType.HTTP
            )

            assert doc is not None
            assert doc.page_content == "generic"
            assert degradable is True
        await engine.shutdown()
