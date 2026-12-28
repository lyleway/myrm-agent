"""Tests for the ComputerSession coordinate I/O helpers behind the SDC vision fallback paths.

Covers click bounds checking, zoom crops, typing and key presses that refresh the screenshot, pointer moves, scrolls
and drags, waits, the lazy scaler initialisation of each pointer action, and the permission check delegating to the
backend.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.computer_use.coordinate_scaler import CoordinateScaler
from myrm_agent_harness.toolkits.computer_use.keys import KeyCombo
from myrm_agent_harness.toolkits.computer_use.session import ComputerSession
from myrm_agent_harness.toolkits.computer_use.types import (
    ActionResult,
    ComputerUseConfig,
    PermissionStatus,
    ScreenInfo,
)


class TestComputerSessionCoordinateIo:
    """Cover coordinate I/O helpers in session.py for SDC vision fallback paths."""

    @pytest.fixture
    def backend(self) -> MagicMock:
        b = MagicMock()
        b.screen_info.return_value = ScreenInfo(width=1920, height=1080, dpi_scale=1.0)
        b.screenshot = AsyncMock(return_value=b"\x89PNG\r\n")
        b.click = AsyncMock(return_value=ActionResult(success=True))
        b.type_text = AsyncMock(return_value=ActionResult(success=True))
        b.key = AsyncMock(return_value=ActionResult(success=True))
        b.mouse_move = AsyncMock(return_value=ActionResult(success=True))
        b.scroll = AsyncMock(return_value=ActionResult(success=True))
        b.drag = AsyncMock(return_value=ActionResult(success=True))
        b.wait = AsyncMock(return_value=ActionResult(success=True))
        return b

    @pytest.fixture
    def session(self, backend: MagicMock) -> ComputerSession:
        s = ComputerSession(backend=backend, config=ComputerUseConfig(screenshot_delay=0.0))
        s._scaler = CoordinateScaler(
            screen_width=1920,
            screen_height=1080,
            sent_width=800,
            sent_height=600,
            dpi_scale=1.0,
        )
        return s

    @pytest.mark.asyncio
    async def test_click_at_rejects_out_of_bounds(self, session: ComputerSession) -> None:
        result = await session.click_at(900, 700)
        assert result.success is False
        assert "out of bounds" in (result.error or "")

    @pytest.mark.asyncio
    async def test_zoom_region_returns_crop(self, session: ComputerSession, backend: MagicMock) -> None:
        with patch.object(session._processor, "crop_and_process", return_value=("b64crop", (200, 200))):
            result = await session.zoom_region(100, 100, size=400)
        assert result.success is True
        assert result.screenshot_base64 == "b64crop"
        backend.screenshot.assert_awaited()

    @pytest.mark.asyncio
    async def test_type_text_and_key_press_refresh_screenshot(self, session: ComputerSession) -> None:
        with patch.object(session, "take_screenshot", new_callable=AsyncMock) as mock_ss:
            mock_ss.return_value = ActionResult(success=True, screenshot_base64="ss", screenshot_size=(800, 600))
            typed = await session.type_text("hello")
            keyed = await session.key_press(KeyCombo(frozenset(), "enter"))
        assert typed.success is True
        assert keyed.success is True
        assert typed.screenshot_base64 == "ss"

    @pytest.mark.asyncio
    async def test_mouse_move_scroll_drag(self, session: ComputerSession, backend: MagicMock) -> None:
        with patch.object(session, "take_screenshot", new_callable=AsyncMock) as mock_ss:
            mock_ss.return_value = ActionResult(success=True, screenshot_base64="ss", screenshot_size=(800, 600))
            await session.mouse_move_to(10, 20)
            await session.scroll_at(10, 20, "down", 2)
            await session.drag(0, 0, 50, 50)
        backend.mouse_move.assert_awaited_once()
        backend.scroll.assert_awaited_once()
        backend.drag.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_wait_seconds_returns_a_fresh_screenshot(self, session: ComputerSession) -> None:
        with patch.object(session, "take_screenshot", new_callable=AsyncMock) as mock_ss:
            mock_ss.return_value = ActionResult(success=True, screenshot_base64="ss", screenshot_size=(800, 600))
            waited = await session.wait_seconds(0.01)
        assert waited.screenshot_base64 == "ss"

    @pytest.mark.asyncio
    async def test_lazy_scaler_init_for_mouse_scroll_drag(self, backend: MagicMock) -> None:
        session = ComputerSession(backend=backend, config=ComputerUseConfig(screenshot_delay=0.0))
        assert session.scaler is None

        with patch.object(session._processor, "process", return_value=("b64", (800, 600))):
            await session.mouse_move_to(10, 20)

        assert session.scaler is not None
        backend.mouse_move.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_scroll_at_lazy_scaler_init(self, backend: MagicMock) -> None:
        session = ComputerSession(backend=backend, config=ComputerUseConfig(screenshot_delay=0.0))
        with patch.object(session._processor, "process", return_value=("b64", (800, 600))):
            await session.scroll_at(10, 20, "down", 2)
        backend.scroll.assert_awaited_once()
        assert session.scaler is not None

    @pytest.mark.asyncio
    async def test_drag_lazy_scaler_init(self, backend: MagicMock) -> None:
        session = ComputerSession(backend=backend, config=ComputerUseConfig(screenshot_delay=0.0))
        with patch.object(session._processor, "process", return_value=("b64", (800, 600))):
            await session.drag(0, 0, 50, 50)
        backend.drag.assert_awaited_once()
        assert session.scaler is not None

    @pytest.mark.asyncio
    async def test_check_permissions_delegates_to_backend(self, backend: MagicMock) -> None:
        expected = PermissionStatus(accessibility=True, screen_recording=True)
        backend.check_permissions = AsyncMock(return_value=expected)
        session = ComputerSession(backend=backend, config=ComputerUseConfig())
        result = await session.check_permissions()
        assert result is expected

    @pytest.mark.asyncio
    async def test_zoom_region_lazy_scaler_init(self, backend: MagicMock) -> None:
        session = ComputerSession(backend=backend, config=ComputerUseConfig(screenshot_delay=0.0))
        with (
            patch.object(session._processor, "process", return_value=("b64", (800, 600))),
            patch.object(
                session._processor,
                "crop_and_process",
                return_value=("b64crop", (200, 200)),
            ),
        ):
            result = await session.zoom_region(100, 100, size=400)
        assert result.success is True
        assert session.scaler is not None
