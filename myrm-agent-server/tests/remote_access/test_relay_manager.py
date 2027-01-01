"""The relay manager: saved settings, the connector it runs, and what it advertises to phones."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from http import HTTPStatus
from pathlib import Path

import pytest

from app.config.settings import settings
from app.remote_access.relay import LinkState, RelayConfigError, RelayManager
from app.remote_access.relay import manager as manager_module
from app.remote_access.relay.config import load_settings
from app.server.runtime_dev_info import get_runtime_dev_info
from tests.support.relay_rig import FAST_BACKOFF, STEP_SECONDS, TOKEN, FakeRelay, WebUI

_OTHER_TOKEN = "o" * 32


@pytest.fixture(autouse=True)
def _local_state(tmp_path: Path, webui: WebUI, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    monkeypatch.setattr(settings.webui, "port", webui.port)
    monkeypatch.setattr(manager_module, "get_runtime_dev_info", lambda: {**get_runtime_dev_info(), "backend_port": webui.port})
    monkeypatch.setattr(manager_module, "is_sandbox", lambda: False)


@pytest.fixture
async def manager() -> AsyncIterator[RelayManager]:
    value = RelayManager(backoff=FAST_BACKOFF)
    yield value
    await value.shutdown()


async def reaches(manager: RelayManager, state: LinkState) -> None:
    async with asyncio.timeout(STEP_SECONDS):
        while manager.status().state is not state:
            await asyncio.sleep(0.01)


async def test_a_new_relay_needs_both_an_address_and_a_token(manager: RelayManager) -> None:
    with pytest.raises(RelayConfigError, match="address and token"):
        await manager.configure(base_url="https://relay.example.com")
    with pytest.raises(RelayConfigError, match="address and token"):
        await manager.configure(token=TOKEN)
    assert load_settings() is None
    assert manager.status().state is LinkState.OFF


async def test_a_bad_address_or_token_changes_nothing(manager: RelayManager, fake_relay: FakeRelay) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.CONNECTED)
    saved = load_settings()

    with pytest.raises(RelayConfigError):
        await manager.configure(base_url="ftp://nope")
    with pytest.raises(RelayConfigError):
        await manager.configure(token="short")

    assert load_settings() == saved
    assert manager.status().state is LinkState.CONNECTED
    assert len(fake_relay.handshakes) == 1


async def test_configuring_connects_and_the_link_is_offered_only_while_connected(
    manager: RelayManager, fake_relay: FakeRelay
) -> None:
    assert manager.link_base() is None
    status = await manager.configure(base_url=fake_relay.base_url, token=TOKEN)

    assert status.configured and status.base_url == fake_relay.base_url
    assert status.link_base == ""
    await reaches(manager, LinkState.CONNECTED)
    final = manager.status()
    assert final.link_base == f"{fake_relay.base_url}/d/{final.device_id}"
    assert manager.link_base() == final.link_base
    assert manager.relay_url() == fake_relay.base_url


async def test_the_token_is_never_part_of_the_status(manager: RelayManager, fake_relay: FakeRelay) -> None:
    status = await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    assert TOKEN not in repr(status)
    assert TOKEN not in repr(manager.status())


async def test_the_link_disappears_while_the_relay_is_unreachable_and_returns_with_it(
    manager: RelayManager, fake_relay: FakeRelay
) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    socket = await fake_relay.connection()
    await reaches(manager, LinkState.CONNECTED)

    fake_relay.reject_status = HTTPStatus.SERVICE_UNAVAILABLE
    await socket.close(1001)
    await reaches(manager, LinkState.CONNECTING)
    assert manager.link_base() is None
    assert manager.status().error

    fake_relay.reject_status = None
    await reaches(manager, LinkState.CONNECTED)
    assert manager.link_base() is not None
    assert manager.status().error == ""


async def test_settings_survive_a_restart_and_the_connection_comes_back(manager: RelayManager, fake_relay: FakeRelay) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.CONNECTED)
    before = manager.status()
    await manager.shutdown()

    restarted = RelayManager(backoff=FAST_BACKOFF)
    try:
        await restarted.restore()
        await reaches(restarted, LinkState.CONNECTED)
        after = restarted.status()
    finally:
        await restarted.shutdown()

    assert after.device_id == before.device_id
    assert after.link_base == before.link_base
    assert fake_relay.handshakes[-1].headers["Authorization"] == f"Bearer {TOKEN}"


async def test_a_relay_left_switched_off_stays_off_after_a_restart(manager: RelayManager, fake_relay: FakeRelay) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.CONNECTED)
    await manager.configure(enabled=False)
    assert manager.status().state is LinkState.OFF

    restarted = RelayManager(backoff=FAST_BACKOFF)
    await restarted.restore()

    assert restarted.status().state is LinkState.OFF
    assert restarted.status().configured
    assert len(fake_relay.handshakes) == 1


async def test_nothing_is_restored_when_nothing_was_saved(manager: RelayManager) -> None:
    await manager.restore()
    assert manager.status() == manager.status().__class__(LinkState.OFF, False, "", "", "", "")


async def test_a_managed_sandbox_never_connects_a_relay(
    manager: RelayManager, fake_relay: FakeRelay, monkeypatch: pytest.MonkeyPatch
) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.CONNECTED)
    await manager.shutdown()

    monkeypatch.setattr(manager_module, "is_sandbox", lambda: True)
    sandboxed = RelayManager(backoff=FAST_BACKOFF)
    await sandboxed.restore()

    assert sandboxed.status().state is LinkState.OFF
    assert len(fake_relay.handshakes) == 1


async def test_switching_off_disconnects_and_switching_on_reconnects(manager: RelayManager, fake_relay: FakeRelay) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    socket = await fake_relay.connection()
    await reaches(manager, LinkState.CONNECTED)

    off = await manager.configure(enabled=False)
    await fake_relay.closed()

    assert off.state is LinkState.OFF and off.configured and off.link_base == ""
    assert manager.link_base() is None and manager.relay_url() == ""
    assert socket.close_code == 1001
    assert load_settings() is not None and not load_settings().enabled  # type: ignore[union-attr]

    await manager.configure(enabled=True)
    await reaches(manager, LinkState.CONNECTED)
    assert len(fake_relay.handshakes) == 2


async def test_a_changed_token_reconnects_with_it_and_keeps_the_device_id(manager: RelayManager, fake_relay: FakeRelay) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.CONNECTED)
    device = manager.status().device_id

    await manager.configure(token=_OTHER_TOKEN)
    await fake_relay.connection()
    await fake_relay.connection()
    await reaches(manager, LinkState.CONNECTED)

    assert manager.status().device_id == device
    assert fake_relay.handshakes[-1].headers["Authorization"] == f"Bearer {_OTHER_TOKEN}"


async def test_saving_the_same_settings_again_leaves_a_running_link_alone(manager: RelayManager, fake_relay: FakeRelay) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.CONNECTED)

    await manager.configure(base_url=fake_relay.base_url, token=TOKEN, enabled=True)
    await asyncio.sleep(0.1)

    assert len(fake_relay.handshakes) == 1
    assert manager.status().state is LinkState.CONNECTED


async def test_saving_the_same_settings_again_retries_a_link_that_gave_up(manager: RelayManager, fake_relay: FakeRelay) -> None:
    fake_relay.reject_status = HTTPStatus.FORBIDDEN
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.FAILED)
    assert "rejected" in manager.status().error
    assert manager.link_base() is None

    fake_relay.reject_status = None
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.CONNECTED)

    assert len(fake_relay.handshakes) == 2


async def test_clearing_disconnects_forgets_everything_and_the_next_device_id_is_new(
    manager: RelayManager, fake_relay: FakeRelay
) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.CONNECTED)
    device = manager.status().device_id

    cleared = await manager.clear()

    assert cleared.state is LinkState.OFF and not cleared.configured and cleared.device_id == ""
    assert load_settings() is None
    assert manager.link_base() is None and manager.relay_url() == ""
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    assert manager.status().device_id != device


async def test_an_unexpected_connector_error_is_reported_instead_of_leaving_the_link_looking_alive(
    manager: RelayManager, fake_relay: FakeRelay, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def explode(_self: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(manager_module.Connector, "run", explode)
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await reaches(manager, LinkState.FAILED)

    assert "stopped unexpectedly" in manager.status().error
    assert manager.link_base() is None


async def test_shutting_down_disconnects(manager: RelayManager, fake_relay: FakeRelay) -> None:
    await manager.configure(base_url=fake_relay.base_url, token=TOKEN)
    await fake_relay.connection()
    await reaches(manager, LinkState.CONNECTED)

    await manager.shutdown()
    await fake_relay.closed()

    assert manager.status().state is LinkState.OFF
