"""Fixtures shared by the video tests."""

from __future__ import annotations

import asyncio

import pytest

from tests.toolkits.llms.video.runner_support import REAL_SLEEP


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Records every wait the runner asks for and skips it."""
    recorded: list[float] = []

    async def _record(delay: float) -> None:
        recorded.append(delay)
        await REAL_SLEEP(0)

    monkeypatch.setattr(asyncio, "sleep", _record)
    return recorded
