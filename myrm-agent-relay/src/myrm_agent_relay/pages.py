"""The relay's own responses: error pages for browsers, JSON for everything else.

[INPUT]
- (stdlib only)

[OUTPUT]
- Reply: a status, headers and body ready to send
- error_reply: the reply for one of the relay's failure kinds, in the language the client asked for
- plain_reply: a fixed text response (health check, robots)

[POS]
Everything a phone sees that did not come from the desktop. The pages carry no script and no external asset, so
they render with the strictest content policy and cost nothing to serve.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from enum import StrEnum


class Failure(StrEnum):
    NO_DEVICE = "no_device"
    OFFLINE = "offline"
    BUSY = "busy"
    TIMEOUT = "timeout"
    TOO_LARGE = "too_large"
    FORBIDDEN = "forbidden"
    UPSTREAM = "upstream_failed"
    BAD_REQUEST = "bad_request"
    METHOD = "method_not_allowed"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    headers: list[tuple[str, str]]
    body: bytes


_TEXT: dict[Failure, tuple[int, str, str]] = {
    Failure.NO_DEVICE: (
        404,
        "Open the pairing link from your desktop app to connect.",
        "请在电脑端的应用里打开配对链接来连接。",
    ),
    Failure.OFFLINE: (
        502,
        "Your computer is offline. Make sure the desktop app is running, then reload.",
        "你的电脑当前不在线。请确认桌面端正在运行，然后刷新页面。",
    ),
    Failure.BUSY: (503, "The relay is busy. Try again in a moment.", "中继暂时繁忙，请稍后再试。"),
    Failure.TIMEOUT: (504, "Your computer did not answer in time.", "你的电脑没有及时响应。"),
    Failure.TOO_LARGE: (413, "That request is too large to relay.", "这个请求太大，无法转发。"),
    Failure.FORBIDDEN: (403, "This page is not available over remote access.", "这个页面不支持通过远程访问打开。"),
    Failure.UPSTREAM: (502, "The connection to your computer was interrupted.", "与你电脑的连接被中断了。"),
    Failure.BAD_REQUEST: (400, "The request could not be understood.", "无法理解这个请求。"),
    Failure.METHOD: (405, "This method is not supported.", "不支持这个请求方法。"),
    Failure.UNSUPPORTED: (
        426,
        "WebSocket connections are not supported over the relay.",
        "中继不支持 WebSocket 连接。",
    ),
}

_PAGE = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Myrm</title>
<style>
:root{{color-scheme:light dark}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;font:16px/1.6 system-ui,sans-serif;background:Canvas;color:CanvasText}}
main{{max-width:28rem;padding:2rem;text-align:center}}
p{{margin:0;opacity:.8}}
</style></head><body><main><p>{message}</p></main></body></html>
"""

_SECURITY_HEADERS = [
    ("cache-control", "no-store"),
    ("content-security-policy", "default-src 'none'; style-src 'unsafe-inline'"),
    ("referrer-policy", "no-referrer"),
    ("x-content-type-options", "nosniff"),
    ("x-robots-tag", "noindex"),
]


def _prefers_chinese(accept_language: str) -> bool:
    for part in accept_language.split(","):
        tag = part.split(";")[0].strip().lower()
        if tag:
            return tag.startswith("zh")
    return False


def error_reply(failure: Failure, *, accept: str, accept_language: str, retry_after: int | None = None) -> Reply:
    status, english, chinese = _TEXT[failure]
    message = chinese if _prefers_chinese(accept_language) else english
    headers = list(_SECURITY_HEADERS)
    if retry_after is not None:
        headers.append(("retry-after", str(retry_after)))
    if "text/html" in accept:
        lang = "zh" if message is chinese else "en"
        body = _PAGE.format(lang=lang, message=html.escape(message)).encode("utf-8")
        headers.append(("content-type", "text/html; charset=utf-8"))
    else:
        body = json.dumps({"error": failure.value, "message": english}).encode("utf-8")
        headers.append(("content-type", "application/json"))
    return Reply(status, headers, body)


def plain_reply(status: int, text: str) -> Reply:
    headers = [*_SECURITY_HEADERS, ("content-type", "text/plain; charset=utf-8")]
    return Reply(status, headers, text.encode("utf-8"))
