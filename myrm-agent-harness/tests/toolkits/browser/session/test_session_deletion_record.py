"""A deleted session stays deleted: no session's close writes it back until an explicit save re-adds the domain."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from myrm_agent_harness.toolkits.browser.pool import ContextType
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session.origin_visits import track_origin_visits
from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
from myrm_agent_harness.toolkits.browser.session_vault.backends import FileVaultBackend

from .test_session_close_and_components import (
    _DELETED,
    _ORIGIN,
    _SAVED,
    _Pool,
    _set_live_login,
    _vault_on_disk,
    _vault_session,
)

_DOMAIN = "example.com"
_STATE: dict[str, object] = {"cookies": [], "origins": []}


def _vault(tmp_path: Path) -> SessionVault:
    return SessionVault(FileVaultBackend(tmp_path), os.urandom(32))


async def _chat(vault: SessionVault) -> BrowserSession:
    session = BrowserSession(
        _Pool(),
        ContextType.AGENT,
        session_vault=vault,
        auto_restore_domains=[_DOMAIN],
        allow_private_networks=True,
    )
    session._auto_restored = True
    await session.new_tab(f"{_ORIGIN}/")
    track_origin_visits(session._tab_controller.get_active_page().context)
    return session


async def _saved_login(tmp_path: Path) -> tuple[SessionVault, BrowserSession, BrowserSession]:
    """A saved login, and a second session still open with the same login in its context."""
    vault = _vault(tmp_path)
    writer = await _chat(vault)
    _set_live_login(writer, "2")
    assert (await writer.save_session(_DOMAIN)).startswith("Saved")
    open_chat = await _chat(vault)
    _set_live_login(open_chat, "1")
    assert await vault.load(_DOMAIN) is not None
    return vault, writer, open_chat


async def test_the_session_that_deleted_a_login_does_not_write_it_back_on_its_own_close(tmp_path: Path) -> None:
    vault, writer, _ = await _saved_login(tmp_path)

    await writer.delete_session(_DOMAIN)
    await writer._auto_save_sessions_before_close()

    assert await vault.load(_DOMAIN) is None


async def test_a_deletion_through_the_rest_route_is_not_written_back_by_an_open_sessions_close(tmp_path: Path) -> None:
    vault, _, open_chat = await _saved_login(tmp_path)

    await vault.delete(_DOMAIN)  # what the REST route does
    await open_chat._auto_save_sessions_before_close()

    assert await vault.load(_DOMAIN) is None


async def test_a_deletion_by_another_session_is_not_written_back_by_an_open_sessions_close(tmp_path: Path) -> None:
    vault, writer, open_chat = await _saved_login(tmp_path)

    await writer.delete_session(_DOMAIN)
    await open_chat._auto_save_sessions_before_close()

    assert await vault.load(_DOMAIN) is None


async def test_an_explicit_save_clears_the_record_so_the_domain_is_written_back_again(tmp_path: Path) -> None:
    vault, writer, open_chat = await _saved_login(tmp_path)
    await writer.delete_session(_DOMAIN)

    assert (await writer.save_session(_DOMAIN)).startswith("Saved")
    await open_chat._auto_save_sessions_before_close()

    assert await vault.load(_DOMAIN) is not None


async def test_a_domain_that_was_never_held_is_marked_on_delete_and_stays_out_of_close_saves(tmp_path: Path) -> None:
    vault = _vault(tmp_path)

    assert await vault.delete("nobody.test") is False

    assert await vault.save("nobody.test", _STATE, unless_deleted=True) is False


async def test_a_present_session_is_removed_by_delete_and_its_record_refuses_write_backs(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    await vault.save(_DOMAIN, _STATE)

    assert await vault.delete(_DOMAIN) is True

    assert await vault.load(_DOMAIN) is None
    assert await vault.save(_DOMAIN, _STATE, unless_deleted=True) is False


async def test_an_explicit_save_re_adds_the_domain_and_clears_the_record(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    await vault.delete(_DOMAIN)

    assert await vault.save(_DOMAIN, _STATE) is True

    assert await vault.load(_DOMAIN) is not None
    assert await vault.save(_DOMAIN, _STATE, unless_deleted=True) is True


async def test_a_failed_explicit_save_leaves_the_record_standing(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    await vault.delete(_DOMAIN)

    with patch.object(vault._backend, "write", AsyncMock(side_effect=OSError("disk full"))), pytest.raises(OSError):
        await vault.save(_DOMAIN, _STATE)

    assert await vault.save(_DOMAIN, _STATE, unless_deleted=True) is False


async def test_a_write_back_and_a_deletion_in_either_order_leave_the_domain_deleted(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    await vault.save(_DOMAIN, _STATE)

    await asyncio.gather(vault.save(_DOMAIN, _STATE, unless_deleted=True), vault.delete(_DOMAIN))

    assert await vault.load(_DOMAIN) is None
    assert await vault.save(_DOMAIN, _STATE, unless_deleted=True) is False


async def test_a_removal_judged_on_bytes_that_a_save_has_replaced_keeps_the_new_session(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    await vault.save(_DOMAIN, _STATE)
    judged = await vault._backend.read(_DOMAIN)
    assert judged is not None
    await vault.save(_DOMAIN, {"cookies": [{"name": "fresh"}], "origins": []})

    assert await vault._remove_if_unchanged(_DOMAIN, judged) is False

    assert await vault.load(_DOMAIN) is not None


class TestVaultMarks:
    """Which saved sessions this browser session has seen, and what a delete does to the live login."""

    async def test_only_the_domains_the_vault_holds_are_marked_as_seen(self) -> None:
        session, _ = await _vault_session([], held=("example.com",))

        await session._note_vault_session("example.com")
        await session._note_vault_session("gone.test")

        assert session._seen_vault_domains == {"example.com"}

    async def test_a_delete_clears_the_live_cookies_of_the_domain_only(self) -> None:
        session, persistence = await _vault_session(["example.com"], "example.com")
        context = session._tab_controller.get_active_page().context
        context.cookies = AsyncMock(
            return_value=[
                {"name": "sid", "value": "1", "domain": ".example.com", "path": "/"},
                {"name": "lang", "value": "en", "domain": "example.com", "path": "/"},
                {"name": "sid", "value": "2", "domain": "other.test", "path": "/"},
            ]
        )
        context.clear_cookies = AsyncMock()

        with patch.object(persistence, "delete", AsyncMock(return_value=_DELETED)):
            result = await session.delete_session("example.com")

        assert result == _DELETED
        assert context.clear_cookies.await_args_list == [
            call(name="sid", domain=".example.com", path="/"),
            call(name="lang", domain="example.com", path="/"),
        ]

    async def test_a_domain_deleted_before_it_was_ever_saved_is_not_written_back_on_close(self, tmp_path: Path) -> None:
        session, vault = await _vault_on_disk(tmp_path, ["example.com"])

        assert (await session.delete_session("example.com")).startswith("No saved session")
        await session._auto_save_sessions_before_close()

        assert await vault.load("example.com") is None

    async def test_a_login_made_after_a_delete_is_saved_on_close_only_once_saved_explicitly(
        self, tmp_path: Path
    ) -> None:
        session, vault = await _vault_on_disk(tmp_path, ["example.com"])
        await session.delete_session("example.com")
        _set_live_login(session, "2")
        await session._auto_save_sessions_before_close()
        assert await vault.load("example.com") is None

        assert (await session.save_session("example.com")).startswith("Saved")
        _set_live_login(session, "3")
        await session._auto_save_sessions_before_close()

        entry = await vault.load("example.com")
        assert entry is not None
        assert entry.storage_state["cookies"][0]["value"] == "3"

    async def test_a_delete_without_an_open_page_keeps_the_close_save_out(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        vault = MagicMock()
        vault.list_domains = AsyncMock(return_value=[])
        vault.delete = AsyncMock(return_value=True)
        vault.load = AsyncMock(return_value=None)
        session = BrowserSession(
            _Pool(),
            ContextType.AGENT,
            session_vault=vault,
            auto_restore_domains=["example.com"],
            allow_private_networks=True,
        )
        session._auto_restored = True

        with caplog.at_level(logging.WARNING):
            result = await session.delete_session("example.com")
        assert "Failed to clear live cookies for example.com" in caplog.text
        assert result.startswith(_DELETED)
        assert "Its live cookies could not be cleared" in result

        await session.new_tab(f"{_ORIGIN}/")
        _set_live_login(session, "1")
        persistence = session._persistence
        assert persistence is not None

        with patch.object(persistence, "save", AsyncMock(return_value=_SAVED)) as save:
            await session._auto_save_sessions_before_close()

        save.assert_not_awaited()
        assert session._seen_vault_domains == {"example.com"}
