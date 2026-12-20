"""Unit tests for the WeChat extractor's transport: response reading, redirect policy and opener construction."""

from __future__ import annotations

import io
import urllib.error
import urllib.request
from http.client import HTTPMessage
from typing import TYPE_CHECKING, cast

import pytest

from myrm_agent_harness.toolkits.web_fetch.extractors import (
    weixin_extractor as weixin_extractor_module,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.browser.pool.proxy import ProxyPool

_ARTICLE_URL = "https://mp.weixin.qq.com/s/D6PTZsG3DgbEOB11vvQQMA"


class _Headers:
    def __init__(self, charset: str | None) -> None:
        self._charset = charset

    def get_content_charset(self) -> str | None:
        return self._charset


class _Response:
    def __init__(self, body: bytes, charset: str | None) -> None:
        self.headers = _Headers(charset)
        self._body = body

    def read(self, max_bytes: int) -> bytes:
        # The whole body whatever size is asked for, as a server that ignores the cap would send it.
        return self._body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class _Opener:
    def __init__(self, body: bytes, charset: str | None) -> None:
        self._body = body
        self._charset = charset

    def open(self, req: object, timeout: float) -> _Response:
        return _Response(self._body, self._charset)


def _fetch(body: bytes, charset: str | None = "utf-8") -> str | None:
    opener = cast("urllib.request.OpenerDirector", _Opener(body, charset))
    return weixin_extractor_module._fetch_html(_ARTICLE_URL, opener)


def _handlers(opener: urllib.request.OpenerDirector) -> list[urllib.request.BaseHandler]:
    # typeshed leaves `OpenerDirector.handlers` undeclared; it is the list the opener dispatches over.
    return cast("list[urllib.request.BaseHandler]", vars(opener)["handlers"])


def _redirect(target: str) -> urllib.request.Request | None:
    handler = weixin_extractor_module._SameHostRedirectHandler()
    req = urllib.request.Request(_ARTICLE_URL)
    return handler.redirect_request(req, io.BytesIO(), 302, "Found", HTTPMessage(), target)


def test_fetch_html_decodes_response_and_caps_size() -> None:
    assert _fetch(b"hello") == "hello"


@pytest.mark.parametrize(("charset", "encoding"), [("gbk", "gbk"), ("utf-8", "utf-8"), (None, "utf-8")])
def test_fetch_html_decodes_with_the_declared_charset(charset: str | None, encoding: str) -> None:
    text = "微信公众号文章"
    assert _fetch(text.encode(encoding), charset) == text


def test_fetch_html_caps_oversized_response() -> None:
    cap = weixin_extractor_module._MAX_RESPONSE_BYTES
    result = _fetch(b"x" * (cap + 100))
    assert result is not None
    assert len(result) == cap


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
    opener = weixin_extractor_module._build_opener(None)
    redirect_handlers = [h for h in _handlers(opener) if isinstance(h, urllib.request.HTTPRedirectHandler)]
    assert [type(h) for h in redirect_handlers] == [weixin_extractor_module._SameHostRedirectHandler]
    assert redirect_handlers[0].max_redirections == weixin_extractor_module._MAX_REDIRECTS


def test_build_opener_with_proxy_pool() -> None:
    class _Proxy:
        def to_url(self) -> str:
            return "http://proxy.example:8080"

    class _Pool:
        def get_next(self) -> _Proxy:
            return _Proxy()

    opener = weixin_extractor_module._build_opener(cast("ProxyPool", _Pool()))
    proxies = [vars(h)["proxies"] for h in _handlers(opener) if isinstance(h, urllib.request.ProxyHandler)]
    assert proxies == [{"https": "http://proxy.example:8080", "http": "http://proxy.example:8080"}]
