from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.web_fetch.fetchers.http_fetcher import (
    MAX_HTML_BODY_BYTES,
    MAX_PLAIN_TEXT_BODY_BYTES,
    HttpFetcher,
)


def _mock_response(url: str, content_type: str, body: bytes) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.body = body
    response.encoding = "utf-8"
    response.url = url
    response.headers = {"content-type": content_type}
    return response


@pytest.mark.asyncio
async def test_http_fetcher_keeps_non_text_body_whole(install_fake_curl_session: AsyncMock) -> None:
    """A truncated PDF or Office file cannot be parsed, so no text size ceiling applies to it."""
    document = b"%PDF-1.7\n" + b"x" * (MAX_PLAIN_TEXT_BODY_BYTES + 1_000)
    install_fake_curl_session.return_value = _mock_response(
        "https://example.com/paper.pdf", "application/pdf", document
    )

    with patch.dict("os.environ", {"MYRM_ENABLE_SSRF_SHIELD": "false"}):
        result = await HttpFetcher().fetch("https://example.com/paper.pdf")

    assert result is not None
    assert result.raw_body == document
    assert result.html == ""


@pytest.mark.asyncio
async def test_http_fetcher_truncates_text_body_above_cap(install_fake_curl_session: AsyncMock) -> None:
    """Web pages stay capped at the lower ceiling: the HTML pipeline's worst-case input size is bounded by it."""
    page = b"<html><body>" + b"a" * (MAX_HTML_BODY_BYTES + 1_000) + b"</body></html>"
    install_fake_curl_session.return_value = _mock_response("https://example.com/long", "text/html", page)

    with patch.dict("os.environ", {"MYRM_ENABLE_SSRF_SHIELD": "false"}):
        result = await HttpFetcher().fetch("https://example.com/long")

    assert result is not None
    assert result.raw_body is None
    assert len(result.html) == MAX_HTML_BODY_BYTES
    assert result.source_truncated is True


"""Fetchers 核心功能测试"""

import pytest

from myrm_agent_harness.toolkits.web_fetch.fetchers.protocols import (
    FetcherType,
    FetchResult,
)


@pytest.mark.asyncio
async def test_http_fetcher_initialization():
    """测试 HttpFetcher 初始化参数"""

    from myrm_agent_harness.toolkits.browser.pool.proxy import (
        ProxyConfig,
        RoundRobinProxyPool,
    )

    pool = RoundRobinProxyPool([ProxyConfig(server="http://proxy.com:8080")])
    fetcher = HttpFetcher(max_concurrent=10, timeout=15, proxy_pool=pool)

    assert fetcher.fetcher_type == FetcherType.HTTP
    assert fetcher._timeout == 15
    assert fetcher._proxy_pool is pool


@pytest.mark.asyncio
async def test_http_fetcher_shutdown():
    """测试 HttpFetcher 关闭"""
    fetcher = HttpFetcher()

    await fetcher.shutdown()


def test_fetch_result_etag():
    """测试 FetchResult.etag 属性"""
    result = FetchResult(
        html="<html></html>",
        url="https://example.com",
        status_code=200,
        headers={"etag": "123456"},
    )

    assert result.etag == "123456"


def test_fetch_result_last_modified():
    """测试 FetchResult.last_modified 属性"""
    result = FetchResult(
        html="<html></html>",
        url="https://example.com",
        status_code=200,
        headers={"last-modified": "Mon, 23 Mar 2026 00:00:00 GMT"},
    )

    assert result.last_modified == "Mon, 23 Mar 2026 00:00:00 GMT"


def test_fetch_result_raw_body_default():
    """FetchResult.raw_body defaults to None"""
    result = FetchResult(html="<html></html>", url="https://example.com")
    assert result.raw_body is None


def test_fetch_result_raw_body_set():
    """FetchResult.raw_body can hold binary data"""
    pdf_bytes = b"%PDF-1.4 fake content"
    result = FetchResult(html="", url="https://example.com/doc.pdf", raw_body=pdf_bytes)
    assert result.raw_body == pdf_bytes
    assert result.html == ""


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
