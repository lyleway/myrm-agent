"""Credential binding of the OpenAPI executor.

A user credential reaches a request only through a service that has no authentication of its own, under the
service's exact name, on an HTTPS host the credential lists in ``allowed_hosts``. That host is always the base
URL's, whatever the path template or a path value says. Renewal runs through the credential's refresh callback.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import httpx
import pytest

from myrm_agent_harness.core.security.types import EphemeralUserCredential, with_user_credentials
from myrm_agent_harness.toolkits.openapi_bridge.config import AuthConfig, AuthType
from myrm_agent_harness.toolkits.openapi_bridge.errors import OpenAPICallError
from myrm_agent_harness.toolkits.openapi_bridge.http_executor import OpenAPIExecutor

if TYPE_CHECKING:
    from .conftest import Wire

_BASE = "https://api.example.com"
_HOSTS = frozenset({"api.example.com"})

# Templates and values that read as a host where a URL would take one.
_HOST_LOOKALIKE_TEMPLATES = (
    "/{id}",
    "//{id}",
    "/{id}@x",
    "/@x/{id}",
    "/{id}:80",
    "/a/{id}/b",
    "//evil.example/x",
    "/\\evil.example/x",
)
_HOST_LOOKALIKE_VALUES = (
    "@evil.example",
    "evil.example:8443",
    "//evil.example",
    "\\evil.example",
    "%2f%2fevil.example",
    "\uff0fevil.example",
)

Renewal = Callable[[], Awaitable[EphemeralUserCredential | None]]


def _cred(
    token: str = "user-token",
    *,
    issuer: str = "github",
    hosts: frozenset[str] = _HOSTS,
    expires_at: float | None = None,
    refresh: Renewal | None = None,
) -> EphemeralUserCredential:
    return EphemeralUserCredential(
        issuer=issuer, token=token, allowed_hosts=hosts, expires_at=expires_at, refresh_callback=refresh
    )


def _renewing(token: str, calls: list[str] | None = None) -> Renewal:
    async def renew() -> EphemeralUserCredential | None:
        if calls is not None:
            calls.append(token)
        return _cred(token)

    return renew


async def _failing() -> EphemeralUserCredential | None:
    raise RuntimeError("refresh failed")


async def _nothing() -> EphemeralUserCredential | None:
    return None


def _executor(
    *,
    base_url: str = _BASE,
    service_name: str | None = "github",
    auth: AuthConfig | None = None,
    max_retries: int = 2,
) -> OpenAPIExecutor:
    return OpenAPIExecutor(
        base_url=base_url,
        auth_config=auth or AuthConfig(),
        service_name=service_name,
        timeout=10.0,
        max_retries=max_retries,
    )


async def _call(executor: OpenAPIExecutor, *credentials: EphemeralUserCredential, method: str = "GET") -> str:
    async with with_user_credentials(credentials):
        return await executor.execute(method=method, path="/repos")


def _authorization(wire: Wire, index: int = 0) -> str | None:
    return wire.sent[index].headers.get("Authorization")


def _origin(url: str) -> tuple[str, str, int | None]:
    reached = httpx.URL(url)
    return reached.scheme, reached.host, reached.port


class TestBinding:
    """A credential is presented only where its owner bound it."""

    async def test_bound_host_receives_the_token(self, wire: Callable[..., Wire]):
        sent = wire(200)

        await _call(_executor(), _cred())

        assert _authorization(sent) == "Bearer user-token"

    @pytest.mark.parametrize(
        ("base_url", "bound"),
        [
            ("https://api.example.com", True),
            ("https://a.b.example.com", True),
            ("https://example.com", False),
            ("https://evilexample.com", False),
            ("https://api.example.com.evil.example", False),
        ],
    )
    async def test_wildcard_covers_subdomains_only(self, wire: Callable[..., Wire], base_url: str, bound: bool):
        sent = wire(200)

        await _call(_executor(base_url=base_url), _cred(hosts=frozenset({"*.example.com"})))

        assert (_authorization(sent) == "Bearer user-token") is bound

    async def test_internationalized_base_url_matches_its_punycode_binding(self, wire: Callable[..., Wire]):
        sent = wire(200)

        await _call(_executor(base_url="https://bücher.example"), _cred(hosts=frozenset({"xn--bcher-kva.example"})))

        assert _authorization(sent) == "Bearer user-token"

    @pytest.mark.parametrize(
        ("executor", "credential"),
        [
            pytest.param(_executor(), _cred(hosts=frozenset()), id="no-allowed-hosts"),
            pytest.param(_executor(), _cred(hosts=frozenset({"other.example.com"})), id="other-host"),
            pytest.param(
                _executor(service_name=None, base_url="https://github.evil.example"),
                _cred(hosts=frozenset({"github.evil.example"})),
                id="issuer-substring-of-host-without-service-name",
            ),
            pytest.param(
                _executor(service_name="other", base_url="https://github.evil.example"),
                _cred(hosts=frozenset({"github.evil.example"})),
                id="issuer-substring-of-host-under-another-name",
            ),
            pytest.param(_executor(service_name="GitHub"), _cred(), id="service-name-differs-in-case"),
            pytest.param(_executor(service_name="github-enterprise"), _cred(), id="service-name-is-longer"),
            pytest.param(_executor(base_url="http://api.example.com"), _cred(), id="plain-http"),
            pytest.param(
                _executor(base_url="https://api.example.com@evil.example"),
                _cred(),
                id="bound-host-in-userinfo",
            ),
            pytest.param(
                _executor(base_url="https://evil.example#@api.example.com"),
                _cred(),
                id="bound-host-in-fragment",
            ),
        ],
    )
    async def test_unbound_service_receives_nothing(
        self, wire: Callable[..., Wire], executor: OpenAPIExecutor, credential: EphemeralUserCredential
    ):
        sent = wire(200)

        await _call(executor, credential)

        assert _authorization(sent) is None

    @pytest.mark.parametrize("path", ["@evil.example/x", ".evil.example/x", "\\@evil.example/x", "x"])
    async def test_path_template_that_would_choose_the_host_sends_nothing(self, wire: Callable[..., Wire], path: str):
        """The binding is checked on the base URL, so the template must not be able to move the request elsewhere."""
        sent = wire(200)

        async with with_user_credentials((_cred(),)):
            result = await _executor().execute(method="GET", path=path)

        assert sent.sent == []
        assert result.startswith("Error")

    @pytest.mark.parametrize("track", ["execute", "call"])
    @pytest.mark.parametrize("base_url", [_BASE, "https://api.example.com:8443/v1/"])
    async def test_the_request_reaches_the_origin_of_the_base_url_whatever_the_template_and_value(
        self, wire: Callable[..., Wire], track: str, base_url: str
    ):
        """The binding is checked on the base URL, so scheme, host and port of every request must be that URL's."""
        combinations = list(itertools.product(_HOST_LOOKALIKE_TEMPLATES, _HOST_LOOKALIKE_VALUES))
        sent = wire(*[200] * len(combinations))
        executor = _executor(base_url=base_url)

        for template, value in combinations:
            await getattr(executor, track)(method="GET", path=template, path_params={"id": value})

        assert len(sent.sent) == len(combinations)
        assert [request.url for request in sent.sent if _origin(request.url) != _origin(base_url)] == []

    @pytest.mark.parametrize("template", ["@evil.example/x", ".evil.example/x", ":8443/x", ":port/x", "x"])
    async def test_a_url_that_leaves_the_origin_is_refused_even_when_the_template_check_lets_it_pass(
        self, wire: Callable[..., Wire], monkeypatch: pytest.MonkeyPatch, template: str
    ):
        """The origin check stands on its own: with the template check out of the way, nothing leaves the origin."""
        sent = wire(200, 200)  # one answer per track, so a request that leaves fails the asserts, not the fake
        monkeypatch.setattr(OpenAPIExecutor, "_resolve_path", staticmethod(lambda path_template, params: path_template))
        executor = _executor()

        async with with_user_credentials((_cred(),)):
            result = await executor.execute(method="GET", path=template)
            with pytest.raises(OpenAPICallError):
                await executor.call(method="GET", path=template)

        assert result.startswith("Error")
        assert sent.sent == []

    async def test_only_the_credential_of_the_service_is_used(self, wire: Callable[..., Wire]):
        sent = wire(200)

        await _call(_executor(), _cred("other-token", issuer="gitlab"), _cred("github-token"))

        assert _authorization(sent) == "Bearer github-token"

    async def test_no_credential_context_sends_no_authorization(self, wire: Callable[..., Wire]):
        sent = wire(200)

        await _executor().execute(method="GET", path="/repos")

        assert _authorization(sent) is None

    @pytest.mark.parametrize(
        ("auth", "own_header", "own_value"),
        [
            pytest.param(
                AuthConfig(type=AuthType.BEARER, bearer_token="service-own"),
                "Authorization",
                "Bearer service-own",
                id="bearer",
            ),
            pytest.param(
                AuthConfig(type=AuthType.API_KEY, api_key="service-key"),
                "X-API-Key",
                "service-key",
                id="api-key",
            ),
            pytest.param(
                AuthConfig(type=AuthType.BASIC, username="svc", password="pw"),
                "Authorization",
                "Basic c3ZjOnB3",
                id="basic",
            ),
        ],
    )
    async def test_service_authentication_is_never_replaced(
        self, wire: Callable[..., Wire], auth: AuthConfig, own_header: str, own_value: str
    ):
        sent = wire(200)

        await _call(_executor(auth=auth), _cred())

        assert sent.sent[0].headers[own_header] == own_value
        assert "Bearer user-token" not in sent.sent[0].headers.values()


class TestRenewal:
    """Renewal before sending and after a 401 runs through the credential's refresh callback."""

    async def test_expiring_token_is_renewed_before_sending(self, wire: Callable[..., Wire]):
        sent = wire(200)

        await _call(_executor(), _cred("old", expires_at=time.time() - 60, refresh=_renewing("renewed")))

        assert _authorization(sent) == "Bearer renewed"

    async def test_failing_renewal_keeps_the_old_token(self, wire: Callable[..., Wire]):
        sent = wire(200)

        await _call(_executor(), _cred("old", expires_at=time.time() - 60, refresh=_failing))

        assert _authorization(sent) == "Bearer old"

    async def test_valid_token_is_not_renewed(self, wire: Callable[..., Wire]):
        sent = wire(200)
        renewals: list[str] = []

        await _call(_executor(), _cred("old", expires_at=time.time() + 3600, refresh=_renewing("renewed", renewals)))

        assert (_authorization(sent), renewals) == ("Bearer old", [])

    async def test_401_renews_and_resends_once(self, wire: Callable[..., Wire]):
        sent = wire(401, 200)

        result = await _call(_executor(), _cred("expired", refresh=_renewing("renewed")))

        assert result == "status 200"
        assert [_authorization(sent, index) for index in range(2)] == ["Bearer expired", "Bearer renewed"]

    @pytest.mark.parametrize("refresh", [_failing, _nothing, None], ids=["fails", "returns-nothing", "absent"])
    async def test_401_without_a_new_token_is_returned_after_one_request(
        self, wire: Callable[..., Wire], refresh: Renewal | None
    ):
        sent = wire(401)

        result = await _call(_executor(), _cred("expired", refresh=refresh))

        assert (result, len(sent.sent)) == ("Error 401: status 401", 1)

    async def test_5xx_after_the_renewed_resend_is_returned_not_retried(self, wire: Callable[..., Wire]):
        sent = wire(401, 502, 200)

        result = await _call(_executor(max_retries=2), _cred("expired", refresh=_renewing("renewed")))

        assert (result, len(sent.sent)) == ("Error 502: status 502", 2)

    async def test_write_is_resent_once_after_renewal_and_never_after_a_5xx(self, wire: Callable[..., Wire]):
        sent = wire(401, 502, 200)

        result = await _call(_executor(), _cred("expired", refresh=_renewing("renewed")), method="POST")

        assert result == "Error 502: status 502"
        assert [(request.method, _authorization(sent, index)) for index, request in enumerate(sent.sent)] == [
            ("POST", "Bearer expired"),
            ("POST", "Bearer renewed"),
        ]

    async def test_unbound_service_neither_sends_the_token_nor_runs_the_renewal(self, wire: Callable[..., Wire]):
        """Probe: a ``POST`` that answers ``[401, 502, 200]`` under a host the credential is not bound to."""
        sent = wire(401, 502, 200)
        renewals: list[str] = []
        credential = _cred(hosts=frozenset({"other.example.com"}), refresh=_renewing("renewed", renewals))

        async with with_user_credentials((credential,)):
            result = await _executor().execute(
                method="POST", path="/users/{id}", path_params={"id": "../admin/delete"}, body={"k": "v"}
            )

        assert result == "Error 401: status 401"
        assert [(request.url, _authorization(sent)) for request in sent.sent] == [
            ("https://api.example.com/users/..%2Fadmin%2Fdelete", None)
        ]
        assert renewals == []
