"""Tests for E2EE session sliding refresh."""

from __future__ import annotations

import asyncio

import pytest

from app.remote_access.e2ee import E2EECryptoError, FrameContext, FrameKind, generate_keypair, get_e2ee_session_store
from tests.support.e2ee_browser import E2EEBrowser


@pytest.mark.asyncio
async def test_e2ee_session_refresh_extends_expiry() -> None:
    store = get_e2ee_session_store()
    public, secret = generate_keypair()
    _, hello = E2EEBrowser.begin(public)
    session, _ = await store.create_from_hello(hello=hello, static_secret=secret, ttl_seconds=60)
    original_expires = session.expires_at
    await asyncio.sleep(0.01)

    await store.refresh(session.session_id)

    refreshed = await store.get(session.session_id)
    assert refreshed is not None
    assert refreshed.expires_at > original_expires


@pytest.mark.asyncio
async def test_a_refresh_keeps_the_counters_of_the_session() -> None:
    """The session is refreshed in place: a replaced one would forget which frames it has opened."""
    store = get_e2ee_session_store()
    browser = await E2EEBrowser.connect()
    session = await store.get(browser.session_id)
    assert session is not None
    context = FrameContext(method="POST", path="/p")
    frame = browser.seal(FrameKind.BODY, "POST", "/p", b"x")
    assert session.open(frame, context, FrameKind.BODY) == b"x"

    await store.refresh(browser.session_id)

    assert await store.get(browser.session_id) is session
    with pytest.raises(E2EECryptoError):
        session.open(frame, context, FrameKind.BODY)
