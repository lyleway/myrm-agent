"""SSRF guard tests for webhook publication egress."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services.hosting.ssrf_guard import PinnedWebhookTarget, SSRFValidationError, pin_webhook_target, validate_webhook_url

_PUBLIC_ANSWER = [(2, 1, 6, "", ("8.8.8.8", 0))]
_INTERNAL_ADDRESSES = ["169.254.169.254", "100.64.0.7", "224.0.0.1", "fe80::1", "::ffff:10.0.0.1"]


def test_validate_webhook_url_blocks_localhost() -> None:
    with pytest.raises(SSRFValidationError):
        validate_webhook_url("https://127.0.0.1/hook")


def test_validate_webhook_url_blocks_private_ip_resolution() -> None:
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.1", 0))]):
        with pytest.raises(SSRFValidationError):
            validate_webhook_url("https://internal.example/hook")


def test_validate_webhook_url_allows_public_ip() -> None:
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("8.8.8.8", 0))]):
        assert validate_webhook_url("https://public.example/hook") == "https://public.example/hook"


@pytest.mark.parametrize("address", _INTERNAL_ADDRESSES)
def test_validate_webhook_url_blocks_every_internal_address_class(address: str) -> None:
    """Cloud metadata, carrier-grade NAT, multicast, link-local and IPv4-mapped private answers all stay blocked."""
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=[(2, 1, 6, "", (address, 0))]):
        with pytest.raises(SSRFValidationError, match="blocked address"):
            validate_webhook_url("https://internal.example/hook")


def test_validate_webhook_url_allows_the_fake_ip_range_proxies_hand_out_for_public_names() -> None:
    """A fake-IP proxy (Clash, Surge) answers every public name with a 198.18.0.0/15 address; that is not an internal host."""
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("198.18.0.156", 0))]):
        assert validate_webhook_url("https://public.example/hook") == "https://public.example/hook"


@pytest.mark.asyncio
async def test_webhook_client_does_not_follow_redirect_to_private_ip() -> None:
    from app.services.hosting.packager import PublishFile
    from app.services.hosting.providers.http_webhook import HttpWebhookProvider
    from app.services.hosting.types import HostingTarget

    provider = HttpWebhookProvider()
    target = HostingTarget(
        id="wh-1",
        name="Webhook",
        provider_type="http_webhook",
        config={"webhook_url": "https://safe.example/hook"},
        is_default=False,
    )
    files = {"index.html": PublishFile(path="index.html", content="<html/>")}

    request = httpx.Request("POST", "https://safe.example/hook")
    response = httpx.Response(302, headers={"location": "http://127.0.0.1/evil"}, request=request)

    async def handler(request: httpx.Request) -> httpx.Response:
        return response

    transport = httpx.MockTransport(handler)
    pinned = PinnedWebhookTarget(request_url="https://safe.example/hook", headers={}, extensions={})
    with patch("app.services.hosting.providers.http_webhook.pin_webhook_target", new=AsyncMock(return_value=pinned)):
        with patch(
            "app.services.hosting.providers.http_webhook.httpx.AsyncClient",
            return_value=httpx.AsyncClient(transport=transport, follow_redirects=False),
        ):
            result = await provider.publish(
                target=target,
                credentials={},
                artifact_id="art-1",
                artifact_name="demo",
                files=files,
                existing_project_ref=None,
            )

    assert result.success is False
    assert result.status == "ERROR"


@pytest.mark.asyncio
async def test_pin_webhook_target_dials_the_vetted_address_and_keeps_the_host_name() -> None:
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=_PUBLIC_ANSWER):
        target = await pin_webhook_target("https://public.example:8443/hook?x=1")

    assert target.request_url == "https://8.8.8.8:8443/hook?x=1"
    assert target.headers == {"Host": "public.example:8443"}
    assert target.extensions == {"sni_hostname": "public.example"}


@pytest.mark.asyncio
async def test_pin_webhook_target_names_no_tls_server_over_plain_http() -> None:
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=_PUBLIC_ANSWER):
        target = await pin_webhook_target("http://public.example/hook", allow_http=True)

    assert target.request_url == "http://8.8.8.8/hook"
    assert target.headers == {"Host": "public.example"}
    assert target.extensions == {}


@pytest.mark.asyncio
async def test_pin_webhook_target_brackets_an_ipv6_address() -> None:
    answer = [(10, 1, 6, "", ("2606:4700:4700::1111", 0, 0, 0))]
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=answer):
        target = await pin_webhook_target("https://public.example/hook")

    assert target.request_url == "https://[2606:4700:4700::1111]/hook"
    assert target.headers == {"Host": "public.example"}


@pytest.mark.asyncio
async def test_pin_webhook_target_resolves_once_so_a_rebinding_name_cannot_change_the_answer() -> None:
    """The first answer is public, any later lookup would be internal: the connection has to use the first one."""
    answers = [_PUBLIC_ANSWER, [(2, 1, 6, "", ("10.0.0.1", 0))]]
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", side_effect=answers) as resolver:
        target = await pin_webhook_target("https://rebind.example/hook")

    assert target.request_url == "https://8.8.8.8/hook"
    assert resolver.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("address", _INTERNAL_ADDRESSES)
async def test_pin_webhook_target_blocks_every_internal_address_class(address: str) -> None:
    family = 10 if ":" in address else 2
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=[(family, 1, 6, "", (address, 0))]):
        with pytest.raises(SSRFValidationError, match="(?i)blocked"):
            await pin_webhook_target("https://internal.example/hook")


@pytest.mark.asyncio
async def test_pin_webhook_target_allows_the_fake_ip_range_proxies_hand_out_for_public_names() -> None:
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("198.18.0.156", 0))]):
        target = await pin_webhook_target("https://public.example/hook")

    assert target.request_url == "https://198.18.0.156/hook"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url", ["https://metadata.google.internal/hook", "https://printer.local/hook", "https://api.default.svc/hook"]
)
async def test_pin_webhook_target_blocks_internal_host_names_without_resolving_them(url: str) -> None:
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo") as resolver:
        with pytest.raises(SSRFValidationError):
            await pin_webhook_target(url)

    resolver.assert_not_called()


@pytest.mark.asyncio
async def test_pin_webhook_target_keeps_basic_auth_credentials_of_the_url() -> None:
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=_PUBLIC_ANSWER):
        target = await pin_webhook_target("https://user:pw@public.example/hook")

    assert target.request_url == "https://user:pw@8.8.8.8/hook"


@pytest.mark.asyncio
async def test_pin_webhook_target_keeps_the_scheme_and_localhost_rules() -> None:
    with pytest.raises(SSRFValidationError, match="http or https"):
        await pin_webhook_target("ftp://public.example/hook")
    with pytest.raises(SSRFValidationError, match="HTTP webhooks are disabled"):
        await pin_webhook_target("http://public.example/hook")
    with pytest.raises(SSRFValidationError, match="Localhost"):
        await pin_webhook_target("https://localhost/hook")


@pytest.mark.asyncio
async def test_webhook_publish_dials_the_pinned_address_with_the_host_name_in_header_and_tls_server_name() -> None:
    from app.services.hosting.packager import PublishFile
    from app.services.hosting.providers.http_webhook import HttpWebhookProvider
    from app.services.hosting.types import HostingTarget

    target = HostingTarget(
        id="wh-1",
        name="Webhook",
        provider_type="http_webhook",
        config={"webhook_url": "https://safe.example:8443/hook"},
        is_default=False,
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"url": "https://live.example.com"}, request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    with patch("app.services.hosting.ssrf_guard.socket.getaddrinfo", return_value=_PUBLIC_ANSWER):
        with patch("app.services.hosting.providers.http_webhook.httpx.AsyncClient", return_value=client):
            result = await HttpWebhookProvider().publish(
                target=target,
                credentials={"auth_header": "X-Auth", "auth_value": "secret"},
                artifact_id="art-1",
                artifact_name="demo",
                files={"index.html": PublishFile(path="index.html", content="<html/>")},
                existing_project_ref=None,
            )

    assert result.success is True
    (request,) = seen
    assert (request.url.host, request.url.port) == ("8.8.8.8", 8443)
    assert request.headers["host"] == "safe.example:8443"
    assert request.headers["x-auth"] == "secret"
    assert request.extensions["sni_hostname"] == "safe.example"
