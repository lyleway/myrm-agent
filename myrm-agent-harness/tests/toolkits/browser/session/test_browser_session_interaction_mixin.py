"""Unit tests for BrowserSessionInteractionMixin: visual verification, CAPTCHA hand-off and coordinate interaction.

Strictly unit level: every host attribute is a double, so no browser is launched. The HITL approval wiring of
``interact`` is covered in tests/toolkits/browser/test_browser_session_hitl_caller.py.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.session import browser_session_interaction_mixin as interaction
from myrm_agent_harness.toolkits.browser.session.browser_session_interaction_mixin import (
    BrowserSessionInteractionMixin,
)
from myrm_agent_harness.toolkits.browser.snapshot.aria_types import RefInfo
from myrm_agent_harness.toolkits.browser.utils.page_screenshot import ATTACHED_BUDGET_S, ScreenshotUnavailableError

pytestmark = pytest.mark.asyncio

_CAPTURE = f"{interaction.__name__}.capture_page_screenshot"
_GUARD = "myrm_agent_harness.toolkits.browser.tools.semantic_dom_hitl.enforce_semantic_interaction_guard"
_VERDICT = "Verification passed (Score 5/5): the dialog closed"
_GOAL = "the dialog closes"


@pytest.fixture(autouse=True)
def approve_every_interaction() -> Iterator[None]:
    """The HITL guard is not under test here: it lets every ref through."""
    with patch(_GUARD, new=AsyncMock(return_value=None)):
        yield


@pytest.fixture
def interactor() -> MagicMock:
    return MagicMock(
        interact=AsyncMock(return_value="clicked e5"),
        interact_at=AsyncMock(return_value="clicked at 10,20"),
    )


@pytest.fixture
def verifier() -> MagicMock:
    return MagicMock(verify_action=AsyncMock(return_value=(True, _VERDICT)))


@pytest.fixture
def tab_controller() -> MagicMock:
    return MagicMock()


@pytest.fixture
def session(interactor: MagicMock, verifier: MagicMock, tab_controller: MagicMock) -> BrowserSessionInteractionMixin:
    """The mixin without the aggregate root's __init__ (unit-test seam): every host call is a double."""
    host = object.__new__(BrowserSessionInteractionMixin)
    host._hitl_caller_tool = None
    host._captcha_coordinator = None
    host._ensure_not_user_takeover = AsyncMock()
    host._ensure_components = AsyncMock()
    host._require_interactor = MagicMock(return_value=interactor)
    host._tab_controller = tab_controller
    host.get_ref_info = MagicMock(return_value=RefInfo(role="button", name="Close"))
    host._handle_captcha_if_detected = AsyncMock(return_value=None)
    host._vision_verifier = verifier
    host.notify_progress = AsyncMock()
    host._publish_inspector_view = AsyncMock()
    return host


class TestInteract:
    async def test_without_a_goal_there_is_no_baseline_or_verification(
        self, session: BrowserSessionInteractionMixin, verifier: MagicMock
    ):
        with patch(_CAPTURE, new=AsyncMock()) as capture:
            result = await session.interact("click", "e5")

        assert result == "clicked e5"
        capture.assert_not_awaited()
        verifier.verify_action.assert_not_awaited()
        session._publish_inspector_view.assert_awaited_once()

    async def test_goal_verifies_against_a_baseline_taken_within_the_attached_budget(
        self, session: BrowserSessionInteractionMixin, verifier: MagicMock, tab_controller: MagicMock
    ):
        page = tab_controller.get_active_page.return_value

        with patch(_CAPTURE, new=AsyncMock(return_value=b"baseline")) as capture:
            result = await session.interact("click", "e5", verify_goal=_GOAL)

        capture.assert_awaited_once_with(page, budget_s=ATTACHED_BUDGET_S)
        verifier.verify_action.assert_awaited_once_with(page=page, baseline_screenshot=b"baseline", verify_goal=_GOAL)
        session.notify_progress.assert_awaited_once()
        assert result == f"clicked e5\n\n{_VERDICT}"

    async def test_a_refused_baseline_skips_verification_but_not_the_interaction(
        self,
        session: BrowserSessionInteractionMixin,
        interactor: MagicMock,
        verifier: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ):
        refused = AsyncMock(side_effect=ScreenshotUnavailableError("page busy"))

        with patch(_CAPTURE, new=refused), caplog.at_level(logging.WARNING, logger=interaction.logger.name):
            result = await session.interact("click", "e5", verify_goal=_GOAL)

        assert result == "clicked e5"
        interactor.interact.assert_awaited_once_with("click", "e5", "")
        verifier.verify_action.assert_not_awaited()
        assert "Failed to take baseline screenshot for verification" in caplog.text
        assert "page busy" in caplog.text

    @pytest.mark.parametrize("action", ["click", "dblclick"])
    async def test_a_click_appends_the_captcha_outcome(self, session: BrowserSessionInteractionMixin, action: str):
        session._captcha_coordinator = MagicMock()
        session._handle_captcha_if_detected = AsyncMock(return_value=MagicMock(message="CAPTCHA solved"))

        result = await session.interact(action, "e5")

        assert result == "clicked e5\nCAPTCHA solved"

    async def test_a_click_that_raised_no_captcha_keeps_the_result(self, session: BrowserSessionInteractionMixin):
        session._captcha_coordinator = MagicMock()

        result = await session.interact("click", "e5")

        assert result == "clicked e5"
        session._handle_captcha_if_detected.assert_awaited_once()

    async def test_other_actions_never_look_for_a_captcha(self, session: BrowserSessionInteractionMixin):
        session._captcha_coordinator = MagicMock()

        await session.interact("type", "e5", "hello")

        session._handle_captcha_if_detected.assert_not_awaited()


class TestInteractAt:
    async def test_acts_at_the_coordinates_and_republishes_the_view(
        self, session: BrowserSessionInteractionMixin, interactor: MagicMock, tab_controller: MagicMock
    ):
        result = await session.interact_at("drag", 10, 20, text="note", target_x=30, target_y=40)

        interactor.interact_at.assert_awaited_once_with("drag", 10, 20, "note", 30, 40)
        tab_controller.clear_text_snapshot.assert_called_once()
        session._publish_inspector_view.assert_awaited_once()
        assert result == "clicked at 10,20"

    async def test_goal_verifies_against_a_baseline_taken_within_the_attached_budget(
        self, session: BrowserSessionInteractionMixin, verifier: MagicMock, tab_controller: MagicMock
    ):
        page = tab_controller.get_active_page.return_value

        with patch(_CAPTURE, new=AsyncMock(return_value=b"baseline")) as capture:
            result = await session.interact_at("click", 10, 20, verify_goal=_GOAL)

        capture.assert_awaited_once_with(page, budget_s=ATTACHED_BUDGET_S)
        verifier.verify_action.assert_awaited_once_with(page=page, baseline_screenshot=b"baseline", verify_goal=_GOAL)
        session.notify_progress.assert_awaited_once()
        assert result == f"clicked at 10,20\n\n{_VERDICT}"

    async def test_a_refused_baseline_skips_verification_but_not_the_interaction(
        self,
        session: BrowserSessionInteractionMixin,
        interactor: MagicMock,
        verifier: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ):
        refused = AsyncMock(side_effect=ScreenshotUnavailableError("page busy"))

        with patch(_CAPTURE, new=refused), caplog.at_level(logging.WARNING, logger=interaction.logger.name):
            result = await session.interact_at("click", 10, 20, verify_goal=_GOAL)

        assert result == "clicked at 10,20"
        interactor.interact_at.assert_awaited_once_with("click", 10, 20, "", None, None)
        verifier.verify_action.assert_not_awaited()
        assert "Failed to take baseline screenshot for coord verification" in caplog.text
        assert "page busy" in caplog.text
