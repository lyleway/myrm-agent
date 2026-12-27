"""The extension bridge guards the client of its Playwright driver before it starts the driver.

The bridge's driver is separate from the browser pool's, and a page of the user's browser can close with a call the
driver has not answered just like a pool page can; without the guard that stops every call on the bridge's driver.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.services.extension.bridge import ExtensionBridgeService


async def test_the_client_of_the_driver_is_guarded_before_the_driver_starts() -> None:
    events: list[str] = []

    async def start() -> MagicMock:
        events.append("driver started")
        return MagicMock()

    with (
        patch("patchright.async_api.async_playwright", return_value=MagicMock(start=start)),
        patch(
            "app.services.extension.bridge.connection.keep_message_loop_alive",
            lambda: events.append("client guarded"),
        ),
    ):
        await ExtensionBridgeService()._ensure_playwright()

    assert events == ["client guarded", "driver started"]
