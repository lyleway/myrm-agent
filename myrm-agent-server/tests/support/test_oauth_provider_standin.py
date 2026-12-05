"""``LoopbackOAuthProvider`` is as strict as the providers a flow test stands it in for.

A test that passes against a lenient provider proves nothing about the handshake, so what the provider insists on is
pinned here: the authorization request it accepts, the redirect it answers with, and the single redemption of a code
for the verifier, client and redirect URI of the request it was issued for.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from tests.support.oauth_provider_standin import ACCESS_TOKEN, LoopbackOAuthProvider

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


def _issued_code(provider: LoopbackOAuthProvider) -> str:
    redirect = _authorize(provider)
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
    assert redeemed.json() == {"access_token": ACCESS_TOKEN, "token_type": "Bearer", "expires_in": 3600}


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
