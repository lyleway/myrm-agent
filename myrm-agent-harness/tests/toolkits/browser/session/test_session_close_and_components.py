"""BrowserSession.close, the sessions it saves on the way out and the components bound to the active page."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from myrm_agent_harness.toolkits.browser.observability import BrowserObservability
from myrm_agent_harness.toolkits.browser.pool import ContextType
from myrm_agent_harness.toolkits.browser.recording_manager import RecordingManager
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session import browser_session_lifecycle_mixin as lifecycle
from myrm_agent_harness.toolkits.browser.session.download.manager import DownloadManager
from myrm_agent_harness.toolkits.browser.session.session_persistence import SessionPersistence

from ..test_browser_session import _FakePool

_SAVED = "Saved encrypted session for example.com (2 cookies, 1 localStorage items)"
_DELETED = "Deleted encrypted session for example.com"


class _Pool(_FakePool):
    def __init__(self) -> None:
        super().__init__()
        self.destroy_context = AsyncMock()


async def _open(*, context_key: str | None = None, vault: bool = False) -> tuple[BrowserSession, _Pool]:
    pool = _Pool()
    session = BrowserSession(
        pool,
        ContextType.AGENT,
        context_key=context_key,
        session_vault=MagicMock() if vault else None,
        allow_private_networks=True,
    )
    await session.new_tab()
    return session, pool


async def _vault_session(
    domains: list[str], *cookie_domains: str, held: tuple[str, ...] = ()
) -> tuple[BrowserSession, SessionPersistence]:
    """A session that saves ``domains`` on close, whose context holds a cookie for each of ``cookie_domains``.

    ``held`` lists the domains the vault holds a readable session for.
    """
    vault = MagicMock()
    vault.load = AsyncMock(side_effect=lambda domain: MagicMock() if domain in held else None)
    session = BrowserSession(
        _Pool(),
        ContextType.AGENT,
        session_vault=vault,
        auto_restore_domains=domains,
        allow_private_networks=True,
    )
    session._auto_restored = True  # these tests are about what happens on the way out
    await session.new_tab()
    cookies = [{"name": "sid", "value": "1", "domain": domain, "path": "/"} for domain in cookie_domains]
    session._tab_controller.get_active_page().context.storage_state = AsyncMock(
        return_value={"cookies": cookies, "origins": []}
    )
    persistence = session._persistence
    assert persistence is not None
    return session, persistence


class TestClose:
    async def test_the_context_of_the_session_is_destroyed_once_its_tabs_are_released(self) -> None:
        session, pool = await _open(context_key="ctx-1")

        await session.close()

        pool.destroy_context.assert_awaited_once_with("ctx-1", only_if_idle=True)
        assert session._context_key is None
        assert session.list_tabs() == []

    async def test_a_context_that_cannot_be_destroyed_is_logged_and_kept(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        session, pool = await _open(context_key="ctx-1")
        pool.destroy_context.side_effect = RuntimeError("context busy")

        with caplog.at_level(logging.WARNING, logger=lifecycle.logger.name):
            await session.close()

        assert "Failed to destroy context during session close: context busy" in caplog.text
        assert session._context_key == "ctx-1"
        assert session.list_tabs() == []

    async def test_expired_vault_entries_are_cleaned_up(self) -> None:
        session, _ = await _open(vault=True)
        assert session._persistence is not None

        with patch.object(session._persistence, "cleanup_expired", AsyncMock()) as cleanup:
            await session.close()

        cleanup.assert_awaited_once()

    async def test_downloads_are_cleaned_up(self) -> None:
        session, _ = await _open()
        manager = MagicMock(spec=DownloadManager)
        session._download_manager = manager

        await session.close()

        manager.cleanup.assert_awaited_once()

    async def test_recordings_that_are_still_running_are_reported(self, caplog: pytest.LogCaptureFixture) -> None:
        session, _ = await _open()
        recordings = RecordingManager()
        recordings._trace_state.active = True
        recordings._har_state.active = True
        session._recording_manager = recordings

        with caplog.at_level(logging.WARNING, logger=lifecycle.logger.name):
            await session.close()

        assert "Trace recording was still active during session close" in caplog.text
        assert "HAR recording was still active during session close" in caplog.text

    async def test_the_video_of_the_page_is_handed_to_the_recording_cleanup(self) -> None:
        session, _ = await _open()
        session._tab_controller.get_active_page().video = SimpleNamespace(
            path=AsyncMock(return_value="/tmp/rec/v.webm")
        )
        observability = MagicMock(spec=BrowserObservability)
        observability.recording_enabled = True
        session._observability = observability

        await session.close()

        observability.cleanup_recording.assert_called_once_with(Path("/tmp/rec/v.webm"))

    async def test_a_page_without_a_video_is_logged_and_the_cleanup_runs_without_a_path(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        session, _ = await _open()
        observability = MagicMock(spec=BrowserObservability)
        observability.recording_enabled = True
        session._observability = observability

        with caplog.at_level(logging.WARNING, logger=lifecycle.logger.name):
            await session.close()

        assert "Failed to get video path" in caplog.text
        observability.cleanup_recording.assert_called_once_with(None)

    async def test_the_sessions_to_keep_are_saved_while_the_tabs_are_still_open(self) -> None:
        session, persistence = await _vault_session(["example.com"], "example.com")
        tabs_at_save: list[list[str]] = []

        async def record() -> None:
            tabs_at_save.append(session.list_tabs())

        with (
            patch.object(persistence, "cleanup_expired", AsyncMock()),
            patch.object(session, "_auto_save_sessions_before_close", record),
        ):
            await session.close()

        assert [len(tabs) for tabs in tabs_at_save] == [1]
        assert session.list_tabs() == []


class TestAutoSaveOnClose:
    async def test_every_domain_with_live_cookies_is_saved_on_close(self) -> None:
        session, persistence = await _vault_session(
            ["example.com", "other.test", "fresh.test"], ".example.com", "fresh.test"
        )

        with patch.object(persistence, "save", AsyncMock(return_value=_SAVED)) as save:
            await session._auto_save_sessions_before_close()

        context = session._tab_controller.get_active_page().context
        assert [call_.args for call_ in save.await_args_list] == [(context, "example.com"), (context, "fresh.test")]

    async def test_a_domain_the_vault_still_holds_is_saved_on_close(self) -> None:
        session, persistence = await _vault_session(["example.com"], "example.com", held=("example.com",))
        session._seen_vault_domains.add("example.com")

        with patch.object(persistence, "save", AsyncMock(return_value=_SAVED)) as save:
            await session._auto_save_sessions_before_close()

        save.assert_awaited_once()

    async def test_a_session_the_vault_dropped_is_not_written_back_on_close(self) -> None:
        session, persistence = await _vault_session(["example.com"], "example.com")
        session._seen_vault_domains.add("example.com")

        with patch.object(persistence, "save", AsyncMock(return_value=_SAVED)) as save:
            await session._auto_save_sessions_before_close()

        save.assert_not_awaited()

    async def test_a_save_the_persistence_layer_refuses_is_reported_and_not_counted(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        session, persistence = await _vault_session(["example.com"], "example.com")
        refusal = "Error: No cookies or localStorage items matched 'example.com'; nothing was saved."

        with (
            caplog.at_level(logging.INFO, logger=lifecycle.logger.name),
            patch.object(persistence, "save", AsyncMock(return_value=refusal)),
        ):
            await session._auto_save_sessions_before_close()

        assert f"Auto-save skipped for example.com: {refusal}" in caplog.text
        assert "Auto-saved session for domain" not in caplog.text

    async def test_a_save_that_fails_does_not_stop_the_next_domain(self, caplog: pytest.LogCaptureFixture) -> None:
        session, persistence = await _vault_session(["a.test", "b.test"], "a.test", "b.test")

        with (
            caplog.at_level(logging.WARNING, logger=lifecycle.logger.name),
            patch.object(persistence, "save", AsyncMock(side_effect=[RuntimeError("vault locked"), _SAVED])) as save,
        ):
            await session._auto_save_sessions_before_close()

        assert save.await_count == 2
        assert "Auto-save failed for a.test: vault locked" in caplog.text

    async def test_without_persistence_nothing_is_read_or_saved(self) -> None:
        session, _ = await _vault_session(["example.com"], "example.com")
        session._persistence = None
        read_state = session._tab_controller.get_active_page().context.storage_state

        await session._auto_save_sessions_before_close()

        read_state.assert_not_awaited()

    async def test_a_context_that_cannot_be_read_skips_the_save(self, caplog: pytest.LogCaptureFixture) -> None:
        session, persistence = await _vault_session(["example.com"], "example.com")
        session._tab_controller.get_active_page().context.storage_state = AsyncMock(
            side_effect=RuntimeError("context closed")
        )

        with (
            caplog.at_level(logging.WARNING, logger=lifecycle.logger.name),
            patch.object(persistence, "save", AsyncMock()) as save,
        ):
            await session._auto_save_sessions_before_close()

        save.assert_not_awaited()
        assert "Auto-save skipped (cannot access browser context): context closed" in caplog.text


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

    async def test_a_login_made_after_a_delete_is_saved_on_close(self) -> None:
        session, persistence = await _vault_session(["example.com"])
        session._seen_vault_domains.add("example.com")

        with patch.object(persistence, "delete", AsyncMock(return_value=_DELETED)):
            await session.delete_session("example.com")
        assert session._seen_vault_domains == set()

        context = session._tab_controller.get_active_page().context
        new_login = [{"name": "sid", "value": "2", "domain": "example.com", "path": "/"}]
        context.storage_state = AsyncMock(return_value={"cookies": new_login, "origins": []})
        with patch.object(persistence, "save", AsyncMock(return_value=_SAVED)) as save:
            await session._auto_save_sessions_before_close()

        save.assert_awaited_once()

    async def test_a_delete_without_an_open_page_keeps_the_close_save_out(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        vault = MagicMock()
        vault.list_domains = AsyncMock(return_value=[])
        vault.delete = AsyncMock(return_value=True)
        session = BrowserSession(
            _Pool(),
            ContextType.AGENT,
            session_vault=vault,
            auto_restore_domains=["example.com"],
            allow_private_networks=True,
        )
        session._auto_restored = True

        with caplog.at_level(logging.WARNING):
            await session.delete_session("example.com")
        assert "Failed to clear live cookies for example.com" in caplog.text

        await session.new_tab()
        context = session._tab_controller.get_active_page().context
        live_login = [{"name": "sid", "value": "1", "domain": "example.com", "path": "/"}]
        context.storage_state = AsyncMock(return_value={"cookies": live_login, "origins": []})
        persistence = session._persistence
        assert persistence is not None

        with patch.object(persistence, "save", AsyncMock(return_value=_SAVED)) as save:
            await session._auto_save_sessions_before_close()

        save.assert_not_awaited()
        assert session._seen_vault_domains == {"example.com"}


class TestComponents:
    @pytest.mark.parametrize(
        ("require", "missing"),
        [
            ("_require_navigator", "Navigator"),
            ("_require_snapshot_manager", "SnapshotManager"),
            ("_require_interactor", "Interactor"),
            ("_require_extractor", "Extractor"),
        ],
    )
    def test_a_session_without_a_tab_says_which_component_is_missing(self, require: str, missing: str) -> None:
        session = BrowserSession(_Pool(), ContextType.AGENT)

        with pytest.raises(RuntimeError, match=f"{missing} not initialized"):
            getattr(session, require)()

    async def test_components_follow_the_active_tab(self) -> None:
        session, _ = await _open()
        first_tab = session.list_tabs()[0]
        first = session._require_interactor()
        await session._ensure_components()
        assert session._require_interactor() is first

        await session.new_tab()
        second = session._require_interactor()
        assert second is not first

        await session._tab_controller.switch_tab(first_tab)
        await session._ensure_components()
        rebound = session._require_interactor()
        assert rebound is not second
        assert rebound._page is session._tab_controller.get_active_page()

    async def test_the_download_manager_is_attached_to_the_active_page(self) -> None:
        session = BrowserSession(_Pool(), ContextType.AGENT, allow_private_networks=True)
        manager = MagicMock(spec=DownloadManager)
        session._download_manager = manager

        await session.new_tab()

        manager.attach.assert_called_once_with(session._tab_controller.get_active_page())

    async def test_sessions_of_the_auto_restore_domains_are_restored_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        vault = MagicMock()
        vault.load = AsyncMock(side_effect=lambda domain: MagicMock() if domain == "a.test" else None)
        session = BrowserSession(
            _Pool(),
            ContextType.AGENT,
            session_vault=vault,
            auto_restore_domains=["a.test", "b.test"],
            allow_private_networks=True,
        )
        assert session._persistence is not None

        with (
            caplog.at_level(logging.INFO, logger=lifecycle.logger.name),
            patch.object(
                session._persistence, "restore", AsyncMock(side_effect=[None, RuntimeError("vault locked")])
            ) as restore,
        ):
            await session.new_tab()
            await session.new_tab()

        assert [call.args[1] for call in restore.await_args_list] == ["a.test", "b.test"]
        assert session._seen_vault_domains == {"a.test"}
        assert "Auto-restored session for domain: a.test" in caplog.text
        assert "Failed to auto-restore domain b.test: vault locked" in caplog.text
