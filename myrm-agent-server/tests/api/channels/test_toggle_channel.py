"""Channel toggle status contract for channels that were not loaded onto the bus."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.channels.router.channels import toggle_channel
from app.api.channels.schemas import ChannelToggleRequest


@pytest.mark.asyncio
async def test_disabling_an_unloaded_channel_returns_disabled() -> None:
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock()
    db.flush = AsyncMock()
    db.rollback = AsyncMock()
    db.add = MagicMock()
    gateway = MagicMock()
    gateway.bus.get_channel.return_value = None
    gateway.disable_channel = AsyncMock(return_value=False)

    with patch("app.core.channel_bridge.channel_gateway", gateway):
        response = await toggle_channel("telegram", ChannelToggleRequest(enabled=False), db)

    assert response.name == "telegram"
    assert response.enabled is False
    assert response.status == "disabled"
    assert response.connected is False
    gateway.disable_channel.assert_awaited_once_with("telegram")
