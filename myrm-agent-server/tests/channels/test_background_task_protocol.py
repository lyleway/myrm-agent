"""Tests for the background task protocol: ``BackgroundTaskHandler`` compliance and the ``BackgroundTaskInfo`` row."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from app.channels.protocols.background_task import (
    BackgroundTaskHandler,
    BackgroundTaskInfo,
)
from app.channels.types import InboundMessage

# ── BackgroundTaskHandler Protocol tests ───────────────────────────────


class TestBackgroundTaskHandlerProtocol:
    """Tests for BackgroundTaskHandler protocol compliance."""

    def test_protocol_is_runtime_checkable(self) -> None:
        class MockHandler:
            async def spawn_background(self, msg: InboundMessage, prompt: str) -> str:
                return "bg_abc"

            async def cancel_background(self, msg: InboundMessage, task_id: str) -> bool:
                return True

            async def list_background(self, msg: InboundMessage) -> list[BackgroundTaskInfo]:
                return []

            async def steer_background(self, msg: InboundMessage, task_id: str, instruction: str) -> bool:
                return True

        handler = MockHandler()
        assert isinstance(handler, BackgroundTaskHandler)

    def test_non_handler_fails_check(self) -> None:
        class NotAHandler:
            pass

        assert not isinstance(NotAHandler(), BackgroundTaskHandler)

    def test_partial_handler_fails_check(self) -> None:
        class PartialHandler:
            async def spawn_background(self, msg: InboundMessage, prompt: str) -> str:
                return "bg_abc"

        assert not isinstance(PartialHandler(), BackgroundTaskHandler)


# ── BackgroundTaskInfo dataclass tests ─────────────────────────────────


class TestBackgroundTaskInfo:
    def test_frozen(self) -> None:
        info = BackgroundTaskInfo(
            task_id="bg_abc",
            prompt="test prompt",
            status="running",
            created_at=1000.0,
        )
        with pytest.raises(FrozenInstanceError):
            info.task_id = "changed"  # type: ignore[misc]

    def test_optional_fields(self) -> None:
        info = BackgroundTaskInfo(
            task_id="bg_abc",
            prompt="test",
            status="completed",
            created_at=1000.0,
            completed_at=2000.0,
            result_preview="Result...",
        )
        assert info.completed_at == 2000.0
        assert info.result_preview == "Result..."

    def test_defaults(self) -> None:
        info = BackgroundTaskInfo(
            task_id="bg_abc",
            prompt="test",
            status="running",
            created_at=1000.0,
        )
        assert info.completed_at is None
        assert info.result_preview is None
