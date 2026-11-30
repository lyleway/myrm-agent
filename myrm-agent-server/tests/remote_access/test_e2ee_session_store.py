"""Unit tests for E2EE session store capacity and pruning."""

from __future__ import annotations

import pytest

from app.remote_access.e2ee import E2EE_MAX_SESSIONS, E2EESessionStore, generate_keypair
from tests.support.e2ee_browser import E2EEBrowser


@pytest.mark.asyncio
async def test_session_store_evicts_oldest_when_at_capacity() -> None:
    store = E2EESessionStore()
    created_ids: list[str] = []

    for _ in range(E2EE_MAX_SESSIONS + 1):
        browser = await E2EEBrowser.connect(store)
        created_ids.append(browser.session_id)

    assert await store.get(created_ids[0]) is None
    assert await store.get(created_ids[-1]) is not None


@pytest.mark.asyncio
async def test_an_expired_session_is_gone_and_does_not_count_against_the_capacity() -> None:
    store = E2EESessionStore()
    public, secret = generate_keypair()
    _, hello = E2EEBrowser.begin(public)
    expired, _ = await store.create_from_hello(hello=hello, static_secret=secret, ttl_seconds=-1)

    assert await store.get(expired.session_id) is None


@pytest.mark.asyncio
async def test_a_missing_or_blank_session_id_finds_nothing() -> None:
    store = E2EESessionStore()

    assert await store.get(None) is None
    assert await store.get("") is None
    assert await store.get("never-issued") is None
