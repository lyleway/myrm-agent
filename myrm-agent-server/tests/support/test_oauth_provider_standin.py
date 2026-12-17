"""``LoopbackOAuthProvider`` is as strict as the providers a flow test stands it in for.

A test that passes against a lenient provider proves nothing about the handshake, so what the provider insists on is
pinned here: the authorization request it accepts, the redirect it answers with, the single redemption of a code
for the verifier, client and redirect URI of the request it was issued for, the delay of its token answer and the
userinfo it gives only to the access token it issued, and the endpoint of a provider that is down.
"""

from __future__ import annotations

import socket
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from tests.support.oauth_provider_standin import (
    ACCESS_TOKEN,
    REFRESH_TOKEN,
    USER_EMAIL,
    LoopbackOAuthProvider,
    unanswered_endpoint,
)

# The verifier and challenge of RFC 7636, appendix B.
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
AUTHORIZATION_REQUEST = {
    "response_type": "code",
    "client_id": "client",
    "redirect_uri": "http://app.test/callback",
    "state": "state-1",
    "code_challenge": CHALLENGE,
    "code_challenge_method": "S256",
}
REDEMPTION = {
    "grant_type": "authorization_code",
    "client_id": "client",
    "redirect_uri": "http://app.test/callback",
    "code_verifier": VERIFIER,
}
REFUSED_REQUESTS = {
    "implicit-flow": {**AUTHORIZATION_REQUEST, "response_type": "token"},
    "plain-challenge": {**AUTHORIZATION_REQUEST, "code_challenge_method": "plain"},
} | {
    f"without-{missing}": {name: value for name, value in AUTHORIZATION_REQUEST.items() if name != missing}
    for missing in AUTHORIZATION_REQUEST
}
REFUSED_REDEMPTIONS = {
    "wrong-verifier": {"code_verifier": "wrong-verifier"},
    "no-verifier": {"code_verifier": ""},
    "other-client": {"client_id": "another-client"},
    "other-redirect-uri": {"redirect_uri": "http://elsewhere.test/callback"},
}
INVALID_GRANT = {"error": "invalid_grant"}


def _authorize(provider: LoopbackOAuthProvider, request: dict[str, str] | None = None) -> httpx.Response:
    return httpx.get(provider.authorization_endpoint, params=request or AUTHORIZATION_REQUEST)


def _issued_code(provider: LoopbackOAuthProvider, request: dict[str, str] | None = None) -> str:
    redirect = _authorize(provider, request)
    assert redirect.status_code == 302
    return parse_qs(urlsplit(redirect.headers["location"]).query)["code"][0]


def _redeem(provider: LoopbackOAuthProvider, code: str, **changes: str) -> httpx.Response:
    return httpx.post(provider.token_endpoint, data={**REDEMPTION, "code": code, **changes})


def test_a_granted_request_redirects_with_the_state_and_a_code_its_own_verifier_redeems() -> None:
    with LoopbackOAuthProvider() as provider:
        redirect = _authorize(provider)
        result = parse_qs(urlsplit(redirect.headers["location"]).query)
        redeemed = _redeem(provider, result["code"][0])

    assert redirect.status_code == 302 and redirect.headers["location"].split("?")[0] == "http://app.test/callback"
    assert result["state"] == ["state-1"]
    assert redeemed.status_code == 200
    assert redeemed.json() == {
        "access_token": ACCESS_TOKEN,
        "token_type": "Bearer",
        "expires_in": 3600,
        "refresh_token": REFRESH_TOKEN,
    }


def test_a_code_is_redeemed_once() -> None:
    with LoopbackOAuthProvider() as provider:
        code = _issued_code(provider)
        first = _redeem(provider, code)
        again = _redeem(provider, code)

    assert first.status_code == 200
    assert again.status_code == 400 and again.json() == INVALID_GRANT
    assert [form["code"] for form in provider.token_requests] == [code, code]


@pytest.mark.parametrize("changes", REFUSED_REDEMPTIONS.values(), ids=REFUSED_REDEMPTIONS.keys())
def test_a_redemption_that_differs_from_the_authorization_is_refused(changes: dict[str, str]) -> None:
    with LoopbackOAuthProvider() as provider:
        refused = _redeem(provider, _issued_code(provider), **changes)

    assert refused.status_code == 400 and refused.json() == INVALID_GRANT


def test_a_code_nobody_issued_is_refused() -> None:
    with LoopbackOAuthProvider() as provider:
        refused = _redeem(provider, "never-issued")

    assert refused.status_code == 400 and refused.json() == INVALID_GRANT
    assert provider.token_requests == [{**REDEMPTION, "code": "never-issued"}]


def test_a_refusal_redirects_with_the_error_the_explanation_and_the_state_and_issues_no_code() -> None:
    with LoopbackOAuthProvider(decision="deny", explanation="the user said no") as provider:
        redirect = _authorize(provider)
        result = parse_qs(urlsplit(redirect.headers["location"]).query, keep_blank_values=True)

    assert redirect.status_code == 302
    assert result == {"error": ["access_denied"], "error_description": ["the user said no"], "state": ["state-1"]}


@pytest.mark.parametrize("request_fields", REFUSED_REQUESTS.values(), ids=REFUSED_REQUESTS.keys())
def test_a_request_without_what_the_protocol_requires_is_refused(request_fields: dict[str, str]) -> None:
    with LoopbackOAuthProvider() as provider:
        refused = _authorize(provider, request_fields)

    assert refused.status_code == 400 and "location" not in refused.headers


def test_the_token_answer_names_the_scope_the_authorization_asked_for_and_none_it_did_not() -> None:
    with LoopbackOAuthProvider() as provider:
        scoped = _redeem(provider, _issued_code(provider, {**AUTHORIZATION_REQUEST, "scope": "read write"}))
        unscoped = _redeem(provider, _issued_code(provider))

    assert scoped.json()["scope"] == "read write"
    assert "scope" not in unscoped.json()


def test_only_well_formed_authorization_requests_are_recorded_with_their_query() -> None:
    with LoopbackOAuthProvider() as provider:
        _authorize(provider, {**AUTHORIZATION_REQUEST, "scope": "read write"})
        _authorize(provider, {**AUTHORIZATION_REQUEST, "code_challenge_method": "plain"})

    assert provider.authorization_requests == [{**AUTHORIZATION_REQUEST, "scope": "read write"}]


def test_userinfo_answers_the_email_to_the_access_token_it_issued_and_401_to_anything_else() -> None:
    with LoopbackOAuthProvider() as provider:
        answers = [
            httpx.get(provider.userinfo_endpoint, headers=headers)
            for headers in ({"authorization": f"Bearer {ACCESS_TOKEN}"}, {"authorization": "Bearer other"}, {})
        ]

    assert [answer.status_code for answer in answers] == [200, 401, 401]
    assert answers[0].json() == {"email": USER_EMAIL}
    assert provider.userinfo_requests == [f"Bearer {ACCESS_TOKEN}", "Bearer other", ""]


def test_a_token_answer_comes_after_the_delay_whatever_it_is() -> None:
    with LoopbackOAuthProvider(token_delay=0.3) as provider:
        started = time.monotonic()
        refused = _redeem(provider, "never-issued")
        waited = time.monotonic() - started

    assert refused.status_code == 400
    assert waited >= 0.3


def test_the_unanswered_endpoint_refuses_every_connection() -> None:
    port = urlsplit(unanswered_endpoint()).port

    assert port is not None
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=2)
