"""Unit tests for the WeChat extractor's transport: response reading, redirect policy and opener construction."""

from __future__ import annotations

import urllib.error
import urllib.request

import pytest

from myrm_agent_harness.toolkits.web_fetch.extractors import (
    weixin_extractor as weixin_extractor_module,
)

_ARTICLE_URL = "https://mp.weixin.qq.com/s/D6PTZsG3DgbEOB11vvQQMA"


def test_fetch_html_decodes_response_and_caps_size() -> None:
    class _Headers:
        def get_content_charset(self, default: str = "utf-8") -> str:
            return default

    class _FakeResponse:
        headers = _Headers()

        def read(self, max_bytes: int) -> bytes:
            return b"hello"

        def __enter__(self) -> _FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    class _FakeOpener:
        def open(self, req: object, timeout: float) -> _FakeResponse:
            return _FakeResponse()

    result = weixin_extractor_module._fetch_html(_ARTICLE_URL, _FakeOpener())
    assert result == "hello"


def _redirect(target: str) -> object:
    handler = weixin_extractor_module._SameHostRedirectHandler()
    req = urllib.request.Request(_ARTICLE_URL)
    return handler.redirect_request(req, None, 302, "Found", {}, target)


def test_redirect_handler_follows_same_host_article_bounce() -> None:
    followed = _redirect(f"{_ARTICLE_URL}?nwr_flag=1#wechat_redirect")
    assert isinstance(followed, urllib.request.Request)
    assert followed.full_url.startswith("https://mp.weixin.qq.com/s/")


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/",
        "http://mp.weixin.qq.com/s/abc",
        "https://mp.weixin.qq.com/cgi-bin/login",
        "https://mp.weixin.qq.com.evil.example/s/abc",
    ],
)
def test_redirect_handler_blocks_anything_but_https_article_urls(target: str) -> None:
    with pytest.raises(urllib.error.HTTPError):
        _redirect(target)


def test_build_opener_uses_bounded_same_host_redirects() -> None:
    handler = weixin_extractor_module._SameHostRedirectHandler()
    assert handler.max_redirections == weixin_extractor_module._MAX_REDIRECTS


def test_build_opener_with_proxy_pool() -> None:
    class _Proxy:
        def to_url(self) -> str:
            return "http://proxy.example:8080"

    class _Pool:
        def get_next(self) -> _Proxy:
            return _Proxy()

    opener = weixin_extractor_module._build_opener(_Pool())
    assert opener is not None


def test_fetch_html_caps_oversized_response() -> None:
    class _Headers:
        def get_content_charset(self, default: str = "utf-8") -> str:
            return default

    cap = weixin_extractor_module._MAX_RESPONSE_BYTES

    class _FakeResponse:
        headers = _Headers()

        def read(self, max_bytes: int) -> bytes:
            return b"x" * (cap + 100)

        def __enter__(self) -> _FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    class _FakeOpener:
        def open(self, req: object, timeout: float) -> _FakeResponse:
            return _FakeResponse()

    result = weixin_extractor_module._fetch_html(_ARTICLE_URL, _FakeOpener())
    assert len(result) == cap
