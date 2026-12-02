"""``resolve_user_locale`` is the language of system notices sent outside a turn: it never raises, and English is its default."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.core.channel_bridge.locale_provider import resolve_user_locale

# The loader is imported inside the function, so the module attribute is what a call reads.
_LOADER = "app.core.channel_bridge.config_loader.load_user_config_entry"


@pytest.mark.asyncio
async def test_a_saved_language_is_the_language_of_the_notice() -> None:
    with patch(_LOADER, new=AsyncMock(return_value={"locale": "zh-CN"})):
        assert await resolve_user_locale() == "zh-CN"


@pytest.mark.asyncio
@pytest.mark.parametrize("saved", [None, {}, {"locale": ""}])
async def test_a_language_that_was_never_saved_is_english(saved: dict[str, str] | None) -> None:
    with patch(_LOADER, new=AsyncMock(return_value=saved)):
        assert await resolve_user_locale() == "en"


@pytest.mark.asyncio
async def test_settings_that_cannot_be_read_do_not_stop_the_notice_and_it_is_english(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with patch(_LOADER, new=AsyncMock(side_effect=RuntimeError("config store unavailable"))):
        assert await resolve_user_locale() == "en"

    assert "Failed to resolve user locale" in caplog.text
