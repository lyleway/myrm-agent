"""Tests for the system board a ChannelBackgroundTaskHandler keeps its tasks on.

[INPUT]
- app.core.channel_bridge.background_task_handler::ChannelBackgroundTaskHandler (POS: the Kanban-backed spawn of background work)

[OUTPUT]
Pins that the board is created on first use with the handler's concurrency limit, found again by name afterwards, and
remembered once it is known.

[POS]
tests/core/channel_bridge/test_background_task_handler_system_board.py
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.channel_bridge.background_task_handler import ChannelBackgroundTaskHandler


@pytest.fixture
def handler() -> ChannelBackgroundTaskHandler:
    """A fresh ChannelBackgroundTaskHandler."""
    h = ChannelBackgroundTaskHandler()
    h._system_board_id = "board_sys"
    return h


@pytest.fixture
def kanban_svc() -> MagicMock:
    """A KanbanService whose boards are the only thing the handler reads here."""
    svc = MagicMock()
    svc.list_boards = AsyncMock(return_value=[])
    return svc


class TestEnsureSystemBoard:
    """Tests for _ensure_system_board."""

    @pytest.mark.asyncio
    async def test_creates_board_if_not_exists(self, handler: ChannelBackgroundTaskHandler, kanban_svc: MagicMock) -> None:
        handler._system_board_id = None
        kanban_svc.list_boards = AsyncMock(return_value=[])

        mock_board = MagicMock()
        mock_board.board_id = "new_board_123"
        kanban_svc.create_board = AsyncMock(return_value=mock_board)

        with patch("app.services.kanban.KanbanService") as mock_cls:
            mock_cls.get_instance.return_value = kanban_svc
            board_id = await handler._ensure_system_board()

        assert board_id == "new_board_123"
        assert handler._system_board_id == "new_board_123"
        kanban_svc.create_board.assert_called_once()

    @pytest.mark.asyncio
    async def test_board_settings_align_max_concurrent(
        self, handler: ChannelBackgroundTaskHandler, kanban_svc: MagicMock
    ) -> None:
        """BoardSettings.max_concurrent_tasks must equal handler MAX_CONCURRENT_TASKS."""
        from app.core.channel_bridge.background_task_handler import MAX_CONCURRENT_TASKS

        handler._system_board_id = None
        kanban_svc.list_boards = AsyncMock(return_value=[])

        mock_board = MagicMock()
        mock_board.board_id = "board_new"
        kanban_svc.create_board = AsyncMock(return_value=mock_board)

        with patch("app.services.kanban.KanbanService") as mock_cls:
            mock_cls.get_instance.return_value = kanban_svc
            await handler._ensure_system_board()

        call_kwargs = kanban_svc.create_board.call_args.kwargs
        settings = call_kwargs["settings"]
        assert settings.max_concurrent_tasks == MAX_CONCURRENT_TASKS

    @pytest.mark.asyncio
    async def test_reuses_existing_board(self, handler: ChannelBackgroundTaskHandler, kanban_svc: MagicMock) -> None:
        handler._system_board_id = None

        existing_board = MagicMock()
        existing_board.board_id = "existing_board"
        existing_board.name = "__background_tasks__"
        kanban_svc.list_boards = AsyncMock(return_value=[existing_board])

        with patch("app.services.kanban.KanbanService") as mock_cls:
            mock_cls.get_instance.return_value = kanban_svc
            board_id = await handler._ensure_system_board()

        assert board_id == "existing_board"
        kanban_svc.create_board.assert_not_called()

    @pytest.mark.asyncio
    async def test_caches_board_id(self, handler: ChannelBackgroundTaskHandler) -> None:
        handler._system_board_id = "cached_board"
        board_id = await handler._ensure_system_board()
        assert board_id == "cached_board"
