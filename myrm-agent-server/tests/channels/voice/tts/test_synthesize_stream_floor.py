"""The length floor of ``synthesize_stream``.

A fragment is not worth a provider call, so text under the floor is skipped by default; a caller that speaks a
conversation sentence by sentence lowers the floor, because a short sentence is still a reply.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from unittest.mock import patch

import pytest

from app.channels.types import TTSMode, VoiceConfig
from app.channels.voice.tts import synthesize_stream
from app.channels.voice.tts.common import _MIN_TEXT_LENGTH


def _voice() -> VoiceConfig:
    return VoiceConfig(tts_mode=TTSMode.ALWAYS, tts_provider="fake", tts_api_key="sk-test")


async def _fake_provider(text: str, config: VoiceConfig) -> AsyncGenerator[bytes]:
    del config
    yield f"audio:{text}".encode()


async def _spoken(text: str, **floor: int) -> list[bytes]:
    with patch.dict("app.channels.voice.tts.providers._STREAM_PROVIDERS", {"fake": _fake_provider}):
        return [chunk async for chunk in synthesize_stream(text, _voice(), **floor)]


class TestDefaultFloor:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("text", ["好的。", "Done.", "x" * (_MIN_TEXT_LENGTH - 1)])
    async def test_text_under_the_floor_is_skipped(self, text: str) -> None:
        assert await _spoken(text) == []

    @pytest.mark.asyncio
    async def test_text_at_the_floor_is_spoken(self) -> None:
        text = "x" * _MIN_TEXT_LENGTH
        assert await _spoken(text) == [f"audio:{text}".encode()]


class TestLoweredFloor:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("text", ["好的。", "Done.", "嗯"])
    async def test_a_short_sentence_is_spoken(self, text: str) -> None:
        assert await _spoken(text, min_chars=1) == [f"audio:{text}".encode()]

    @pytest.mark.asyncio
    async def test_empty_text_is_still_skipped(self) -> None:
        assert await _spoken("", min_chars=1) == []
