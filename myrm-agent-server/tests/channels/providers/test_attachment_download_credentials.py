"""A channel's API credential reaches its own platform and no host an attachment URL names.

An outbound attachment URL comes from message content (an agent reply that an injected prompt may have shaped), so the
host it names, and every host its redirects name, is a stranger. Each channel is driven through its real,
credential-bearing HTTP client and the real downloader; every request that would leave the process is recorded
(``httpx.AsyncHTTPTransport`` is replaced for all clients) and answered by a canned server.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest

from app.channels.providers.mattermost import MattermostChannel
from app.channels.providers.slack import SlackChannel
from app.channels.providers.zalo import ZaloChannel
from app.channels.types import MediaAttachment, MediaType, OutboundMessage

# Public IP literals: the SSRF guard accepts them without a lookup, and the first one redirects to the second.
_START = "https://93.184.216.34/start.png"
_FINAL = "https://1.1.1.1/final.png"
_FOREIGN_HOSTS = frozenset({"93.184.216.34", "1.1.1.1"})
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@dataclass
class _Wire:
    """Every request any httpx client sent, in order."""

    requests: list[httpx.Request] = field(default_factory=list)


def _json(request: httpx.Request, body: dict[str, object]) -> httpx.Response:
    return httpx.Response(200, json=body, request=request)


def _serve(request: httpx.Request) -> httpx.Response:
    """The canned internet: a redirecting image host, and the three platforms' upload endpoints."""
    url = str(request.url)
    if url == _START:
        return httpx.Response(302, headers={"Location": _FINAL}, request=request)
    if url == _FINAL:
        return httpx.Response(200, content=_PNG, headers={"Content-Type": "image/png"}, request=request)
    path = request.url.path
    if path.endswith("/files.getUploadURLExternal"):
        return _json(request, {"ok": True, "upload_url": "https://files.slack.com/upload/1", "file_id": "F1"})
    if request.url.host == "files.slack.com":
        return httpx.Response(200, request=request)
    if path.endswith("/files.completeUploadExternal"):
        return _json(request, {"ok": True})
    if path.endswith("/api/v4/files"):
        return _json(request, {"file_infos": [{"id": "f1"}]})
    if path.endswith("/api/v4/posts"):
        return _json(request, {"id": "p1"})
    if request.url.host == "openapi.zalo.me" and "/upload/" in path:
        return _json(request, {"error": 0, "data": {"attachment_id": "a1"}})
    return httpx.Response(404, request=request)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> _Wire:
    recorded = _Wire()

    async def handle(_transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        recorded.requests.append(request)
        return _serve(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return recorded


@dataclass(frozen=True)
class _Platform:
    """One channel: its own API host, the secret its client carries, and how to make it upload an attachment."""

    api_host: str
    secret: str
    upload: Callable[[MediaAttachment], Awaitable[None]]


async def _upload_through_slack(attachment: MediaAttachment) -> None:
    assert await SlackChannel(bot_token="xoxb-secret-token")._api.upload_file("C1", attachment, None)


async def _upload_through_mattermost(attachment: MediaAttachment) -> None:
    channel = MattermostChannel(server_url="https://mm.example.com", access_token="mm-secret-token")
    channel._bot_id = "bot"
    channel._api._bot_user_id = "bot"
    message = OutboundMessage(channel="mattermost", recipient_id="ch_1", content="hi", user_id="u1", media=(attachment,))
    assert await channel.send(message) == "p1"


async def _upload_through_zalo(attachment: MediaAttachment) -> None:
    assert await ZaloChannel(access_token="zalo-secret-token")._upload_media(attachment) == "a1"


_PLATFORMS = {
    "slack": _Platform("slack.com", "xoxb-secret-token", _upload_through_slack),
    "mattermost": _Platform("mm.example.com", "mm-secret-token", _upload_through_mattermost),
    "zalo": _Platform("openapi.zalo.me", "zalo-secret-token", _upload_through_zalo),
}


def _carries(request: httpx.Request, secret: str) -> bool:
    return any(secret in value for value in request.headers.values()) or secret in str(request.url)


@pytest.mark.parametrize("platform", _PLATFORMS.values(), ids=_PLATFORMS.keys())
async def test_the_credential_goes_to_the_platform_and_to_no_host_the_attachment_url_names(
    wire: _Wire, platform: _Platform
) -> None:
    await platform.upload(MediaAttachment(media_type=MediaType.IMAGE, url=_START, filename="p.png"))

    foreign = [request for request in wire.requests if request.url.host in _FOREIGN_HOSTS]
    own = [request for request in wire.requests if request.url.host == platform.api_host]
    assert {request.url.host for request in foreign} == _FOREIGN_HOSTS, "the redirect chain was not fetched"
    assert any(_carries(request, platform.secret) for request in own), "the platform client carried no credential"
    assert [request for request in foreign if _carries(request, platform.secret)] == []
    if platform.api_host == "slack.com":
        upload_puts = [request for request in wire.requests if request.method == "PUT"]
        assert len(upload_puts) == 1
        assert upload_puts[0].url.host == "files.slack.com"
        assert not _carries(upload_puts[0], platform.secret), "Slack bot token leaked to upload_url"


@pytest.mark.parametrize(
    "bad_upload_url",
    [
        "http://files.slack.com/upload/1",
        "https://evil.example/upload/1",
        "https://files.slack.com.evil.example/upload/1",
        "https://user:pass@files.slack.com/upload/1",
        "https://files.slack.com:8443/upload/1",
    ],
)
async def test_slack_upload_rejects_untrusted_upload_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, bad_upload_url: str
) -> None:
    recorded = _Wire()

    async def handle(_transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        recorded.requests.append(request)
        if request.url.path.endswith("/files.getUploadURLExternal"):
            return _json(request, {"ok": True, "upload_url": bad_upload_url, "file_id": "F1"})
        return httpx.Response(200, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    report = tmp_path / "a.txt"
    report.write_text("secret-file")
    attachment = MediaAttachment(media_type=MediaType.DOCUMENT, path=str(report), filename="a.txt")

    ok = await SlackChannel(bot_token="xoxb-secret-token")._api.upload_file("C1", attachment, None)

    assert not ok
    assert [request for request in recorded.requests if request.method == "PUT"] == []


async def test_slack_upload_does_not_follow_redirect(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    recorded = _Wire()

    async def handle(_transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        recorded.requests.append(request)
        if request.url.path.endswith("/files.getUploadURLExternal"):
            return _json(request, {"ok": True, "upload_url": "https://files.slack.com/upload/redir", "file_id": "F1"})
        if request.url.host == "files.slack.com":
            return httpx.Response(307, headers={"Location": _FINAL}, request=request)
        return httpx.Response(200, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    report = tmp_path / "a.txt"
    report.write_text("secret-file")
    attachment = MediaAttachment(media_type=MediaType.DOCUMENT, path=str(report), filename="a.txt")

    ok = await SlackChannel(bot_token="xoxb-secret-token")._api.upload_file("C1", attachment, None)

    assert not ok
    assert [request for request in recorded.requests if request.url.host == "1.1.1.1"] == []
    assert [request for request in recorded.requests if request.url.path.endswith("/files.completeUploadExternal")] == []
