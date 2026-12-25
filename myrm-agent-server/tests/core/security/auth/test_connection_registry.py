"""The connection registry: per-class generations, and a close of the revoked classes that is bounded and never cancels a ``send``."""

from __future__ import annotations

import asyncio
import importlib
import logging

import pytest

from app.core.security.auth.connection_registry import ConnectionRegistry, CredentialClass, TrackedConnection

BROWSER, PAIR, OPEN_NETWORK = CredentialClass.BROWSER, CredentialClass.PAIR, CredentialClass.OPEN_NETWORK

# The module ``ConnectionRegistry`` runs from; see ``tests/services/webui/test_credential_revocation.py`` for why the package
# attribute is not trusted under a dotted ``--cov`` source.
registry_module = importlib.import_module("app.core.security.auth.connection_registry")


class _Peer:
    """Records which of its connections were closed; a connection can be made to wait for ``release`` or to fail."""

    def __init__(self) -> None:
        self.closed: list[str] = []
        self.cancelled: list[str] = []
        self.release = asyncio.Event()
        self.flags_seen_by_closes: list[bool] = []

    def connection(
        self, name: str, credential_class: CredentialClass, *, blocked: bool = False, failing: bool = False
    ) -> TrackedConnection:
        connection = TrackedConnection(credential_class, close=lambda: self._close(name, connection, blocked, failing))
        return connection

    async def _close(self, name: str, connection: TrackedConnection, blocked: bool, failing: bool) -> None:
        self.flags_seen_by_closes.append(connection.revoked)
        try:
            if blocked:
                await self.release.wait()
            if failing:
                raise OSError("peer is gone")
        except asyncio.CancelledError:
            self.cancelled.append(name)
            raise
        self.closed.append(name)


def _records_of_registry(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == registry_module.logger.name]


@pytest.fixture
def registry() -> ConnectionRegistry:
    return ConnectionRegistry()


@pytest.fixture
def peer() -> _Peer:
    return _Peer()


@pytest.fixture(autouse=True)
def _short_close_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry_module, "CLOSE_TIMEOUT_SECONDS", 0.05)


async def test_a_class_is_revoked_only_since_the_snapshot_that_precedes_its_revocation(registry: ConnectionRegistry) -> None:
    before = registry.generations()

    await registry.revoke([BROWSER])

    assert registry.revoked_since(before, BROWSER)
    assert not registry.revoked_since(before, PAIR)
    assert not registry.revoked_since(before, OPEN_NETWORK)
    assert not registry.revoked_since(registry.generations(), BROWSER)


async def test_revoking_closes_every_connection_of_the_named_classes_and_no_others(
    registry: ConnectionRegistry, peer: _Peer
) -> None:
    for connection in (
        peer.connection("b1", BROWSER),
        peer.connection("b2", BROWSER),
        peer.connection("p1", PAIR),
        peer.connection("o1", OPEN_NETWORK),
    ):
        registry.register(connection)

    closed = await registry.revoke([BROWSER, PAIR])

    assert closed == 3
    assert sorted(peer.closed) == ["b1", "b2", "p1"]
    assert registry.live_count() == 1


async def test_every_victim_is_marked_revoked_before_any_close_runs(registry: ConnectionRegistry, peer: _Peer) -> None:
    """A handler that writes while the first close is still in flight must already get the error, not write behind the close."""
    for name in ("a", "b", "c"):
        registry.register(peer.connection(name, BROWSER))

    await registry.revoke([BROWSER])

    assert peer.flags_seen_by_closes == [True, True, True]


async def test_revoking_with_nothing_registered_returns_at_once_but_still_moves_the_generation(
    registry: ConnectionRegistry,
) -> None:
    """A connection that is mid-open when its class is revoked has nothing to close yet; the generation is what refuses it."""
    before = registry.generations()

    assert await registry.revoke([PAIR]) == 0
    assert await registry.revoke([]) == 0

    assert registry.revoked_since(before, PAIR)


async def test_a_connection_registered_after_a_revocation_is_not_closed_by_it(registry: ConnectionRegistry, peer: _Peer) -> None:
    await registry.revoke([BROWSER])
    registry.register(peer.connection("late", BROWSER))

    assert await registry.revoke([PAIR]) == 0
    assert peer.closed == []
    assert registry.live_count() == 1


async def test_unregistering_is_idempotent_and_ignores_a_connection_that_revoke_already_took(
    registry: ConnectionRegistry, peer: _Peer
) -> None:
    connection = peer.connection("x", BROWSER)
    registry.register(connection)
    await registry.revoke([BROWSER])

    registry.unregister(connection)
    registry.unregister(connection)

    assert registry.live_count() == 0


async def test_a_peer_that_stopped_reading_delays_the_revocation_only_by_the_bound_and_its_send_is_not_cancelled(
    registry: ConnectionRegistry, peer: _Peer, caplog: pytest.LogCaptureFixture
) -> None:
    registry.register(peer.connection("fast", BROWSER))
    registry.register(peer.connection("stalled", BROWSER, blocked=True))

    with caplog.at_level(logging.WARNING, logger=registry_module.logger.name):
        started = asyncio.get_running_loop().time()
        closed = await registry.revoke([BROWSER])
        waited = asyncio.get_running_loop().time() - started

    assert closed == 2
    assert 0.04 <= waited < 0.5
    assert peer.closed == ["fast"]
    assert "1 revoked connection(s) were still closing" in caplog.text

    peer.release.set()
    await asyncio.sleep(0.01)
    assert peer.closed == ["fast", "stalled"]
    assert peer.cancelled == []
    assert registry._closing == set()  # noqa: SLF001 - the strong references that keep a late close alive must not leak


async def test_a_close_that_fails_does_not_stop_the_others_or_the_revocation(
    registry: ConnectionRegistry, peer: _Peer, caplog: pytest.LogCaptureFixture
) -> None:
    registry.register(peer.connection("gone", BROWSER, failing=True))
    registry.register(peer.connection("ok", BROWSER))

    with caplog.at_level(logging.WARNING, logger=registry_module.logger.name):
        closed = await registry.revoke([BROWSER])

    assert closed == 2
    assert peer.closed == ["ok"]
    assert _records_of_registry(caplog) == []


async def test_a_connection_is_closed_once_its_close_went_out_or_its_peer_is_gone(
    registry: ConnectionRegistry, peer: _Peer
) -> None:
    sent, gone, stalled = (
        peer.connection("sent", BROWSER),
        peer.connection("gone", BROWSER, failing=True),
        peer.connection("stalled", BROWSER, blocked=True),
    )
    for connection in (sent, gone, stalled):
        registry.register(connection)

    await registry.revoke([BROWSER])

    assert sent.closed.is_set() and gone.closed.is_set()
    assert not stalled.closed.is_set()
    peer.release.set()
    await asyncio.sleep(0.01)
    assert stalled.closed.is_set()


async def test_a_failing_close_is_swallowed_and_only_noted_at_debug_level(peer: _Peer, caplog: pytest.LogCaptureFixture) -> None:
    connection = peer.connection("gone", BROWSER, failing=True)

    with caplog.at_level(logging.DEBUG, logger=registry_module.logger.name):
        await connection.close_quietly()

    assert [(record.levelno, record.getMessage()) for record in _records_of_registry(caplog)] == [
        (logging.DEBUG, "Closing a revoked connection failed")
    ]


async def test_closes_that_finish_in_time_log_nothing(
    registry: ConnectionRegistry, peer: _Peer, caplog: pytest.LogCaptureFixture
) -> None:
    for name in ("a", "b"):
        registry.register(peer.connection(name, PAIR))

    with caplog.at_level(logging.DEBUG, logger=registry_module.logger.name):
        await registry.revoke([PAIR])

    assert [record for record in _records_of_registry(caplog) if record.levelno >= logging.INFO] == []
