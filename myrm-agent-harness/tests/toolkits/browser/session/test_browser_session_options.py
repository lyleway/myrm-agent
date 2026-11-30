"""BrowserSession: option values that fall back to a default, and the accessors over its components."""

from __future__ import annotations

import logging
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.captcha import CaptchaCoordinator
from myrm_agent_harness.toolkits.browser.pool import ContextType
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session import browser_session as browser_session_module
from myrm_agent_harness.toolkits.browser.session.dialog_manager import DialogPolicy
from myrm_agent_harness.toolkits.browser.session.snapshot_result import SnapshotResult
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo, SnapshotMeta

from ..test_browser_session import _FakePool

_BUTTON = RefInfo(role="button", name="Go")


def _session(**options: bool) -> BrowserSession:
    return BrowserSession(_FakePool(), ContextType.AGENT, allow_private_networks=True, **options)


class TestOptionFallbacks:
    def test_an_unknown_engine_falls_back_to_the_pool_default(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=browser_session_module.logger.name):
            session = BrowserSession(_FakePool(), ContextType.AGENT, engine_preference="netscape")

        assert session._engine_preference is None
        assert "Invalid engine preference 'netscape'" in caplog.text

    def test_an_unknown_launch_mode_falls_back_to_the_pool_default(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=browser_session_module.logger.name):
            session = BrowserSession(_FakePool(), ContextType.AGENT, launch_mode_preference="teleport")

        assert session._launch_mode_preference is None
        assert "Invalid launch_mode preference 'teleport'" in caplog.text

    def test_an_unknown_dialog_policy_falls_back_to_smart(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=browser_session_module.logger.name):
            session = BrowserSession(_FakePool(), ContextType.AGENT, dialog_policy="maybe")

        assert session._dialog_manager.policy is DialogPolicy.SMART
        assert "Invalid dialog_policy 'maybe'" in caplog.text

    def test_a_known_dialog_policy_is_applied(self) -> None:
        session = BrowserSession(_FakePool(), ContextType.AGENT, dialog_policy="auto_accept")

        assert session._dialog_manager.policy is DialogPolicy.AUTO_ACCEPT

    def test_a_captcha_solver_gives_the_session_a_coordinator(self) -> None:
        with_solver = BrowserSession(_FakePool(), ContextType.AGENT, captcha_solver=MagicMock())
        without_solver = BrowserSession(_FakePool(), ContextType.AGENT)

        assert isinstance(with_solver._captcha_coordinator, CaptchaCoordinator)
        assert without_solver._captcha_coordinator is None


class TestSnapshotAndRefs:
    @staticmethod
    def _result() -> SnapshotResult:
        return SnapshotResult(
            aria_tree='- button "Go" [ref=e1]',
            refs=MappingProxyType({"e1": _BUTTON}),
            meta=SnapshotMeta(ref_count=1, estimated_tokens=5),
            is_incremental=False,
        )

    @pytest.mark.parametrize(("debug_mode", "include_bbox"), [(True, True), (False, False)])
    async def test_debug_mode_asks_for_boxes_on_every_snapshot(self, debug_mode: bool, include_bbox: bool) -> None:
        session = _session(debug_mode=debug_mode)
        await session.new_tab()

        with patch.object(
            session._require_snapshot_manager(), "get_snapshot", AsyncMock(return_value=self._result())
        ) as get_snapshot:
            await session.snapshot(publish_inspector_view=False)

        assert get_snapshot.await_args.kwargs["include_bbox"] is include_bbox

    async def test_the_refs_a_snapshot_handed_out_can_be_read_back(self) -> None:
        session = _session()
        await session.new_tab()

        with patch.object(session._require_snapshot_manager(), "get_snapshot", AsyncMock(return_value=self._result())):
            await session.snapshot(publish_inspector_view=False)

        assert dict(session.get_all_refs()) == {"e1": _BUTTON}
        assert session.get_ref_info("e1") == _BUTTON
        assert session.get_ref_info("e9") is None

    def test_a_session_without_a_tab_has_no_refs(self) -> None:
        session = _session()

        assert dict(session.get_all_refs()) == {}
        assert session.get_ref_info("e1") is None


class TestAccessors:
    def test_the_cached_hash_of_a_domain_is_returned_and_an_unknown_domain_has_none(self) -> None:
        session = _session()
        session._session_hash_cache["example.com"] = "abc"

        assert session.get_session_hash("example.com") == "abc"
        assert session.get_session_hash("other.test") is None

    async def test_web_vitals_are_collected_for_the_active_page(self) -> None:
        session = _session()
        await session.new_tab()
        page = session._tab_controller.get_active_page()
        page.url = "https://example.com/"
        report = SimpleNamespace(to_text=lambda: "LCP 1.2s (good)")

        with patch.object(session._web_vitals, "collect", AsyncMock(return_value=report)) as collect:
            assert await session.get_web_vitals() == "LCP 1.2s (good)"

        collect.assert_awaited_once_with(page, "https://example.com/")
