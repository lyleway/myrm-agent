"""Unit tests for remote-access E2EE key helpers and the session the daemon creates from a browser's hello."""

from __future__ import annotations

import pytest

from app.remote_access.e2ee import (
    E2EECryptoError,
    FrameContext,
    FrameKind,
    HandshakeError,
    b64url_decode,
    b64url_encode,
    generate_keypair,
    get_e2ee_session_store,
    public_key_b64,
    public_key_from_b64,
)
from tests.support.e2ee_browser import E2EEBrowser


def test_a_keypair_is_two_32_byte_keys_of_which_one_is_the_public_half() -> None:
    from nacl import bindings

    public, secret = generate_keypair()

    assert len(public) == len(secret) == 32
    assert bindings.crypto_scalarmult_base(secret) == public


def test_public_keys_round_trip_through_url_safe_base64_without_padding() -> None:
    public, _ = generate_keypair()
    text = public_key_b64(public)

    assert "=" not in text and "+" not in text and "/" not in text
    assert public_key_from_b64(text) == public


@pytest.mark.parametrize("value", [b"", bytes(31), bytes(33)])
def test_a_public_key_of_the_wrong_length_is_refused(value: bytes) -> None:
    with pytest.raises(E2EECryptoError):
        public_key_b64(value)
    with pytest.raises(E2EECryptoError):
        public_key_from_b64(b64url_encode(value))


@pytest.mark.parametrize("value", ["a", "ab\u00e9"])
def test_base64_that_cannot_be_decoded_is_refused(value: str) -> None:
    with pytest.raises(E2EECryptoError):
        b64url_decode(value)


@pytest.mark.asyncio
async def test_the_session_a_handshake_creates_talks_to_the_browser_in_both_directions() -> None:
    browser = await E2EEBrowser.connect()
    session = await get_e2ee_session_store().get(browser.session_id)
    assert session is not None
    context = FrameContext(method="GET", path="/p")

    sealed = session.seal(b"to-browser", context, FrameKind.JSON)
    assert browser.open(FrameKind.JSON, "GET", "/p", sealed) == b"to-browser"

    from_browser = browser.seal(FrameKind.BODY, "GET", "/p", b"to-daemon")
    assert session.open(from_browser, context, FrameKind.BODY) == b"to-daemon"


@pytest.mark.asyncio
async def test_each_handshake_gets_a_session_id_of_its_own() -> None:
    first, second = await E2EEBrowser.connect(), await E2EEBrowser.connect()

    assert first.session_id != second.session_id


@pytest.mark.asyncio
async def test_a_hello_that_does_not_authenticate_creates_no_session() -> None:
    _, daemon_secret = generate_keypair()
    other_public, _ = generate_keypair()
    _, hello = E2EEBrowser.begin(other_public)  # sealed to a key the daemon does not hold

    with pytest.raises(HandshakeError):
        await get_e2ee_session_store().create_from_hello(hello=hello, static_secret=daemon_secret)
