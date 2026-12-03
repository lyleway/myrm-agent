"""A voice agent bridge on a mocked WebSocket, shared by the bridge unit tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast
from unittest.mock import AsyncMock

from app.api.voice.agent_bridge import VoiceAgentBridge
from app.channels.types import VoiceConfig


@dataclass(frozen=True, slots=True)
class FakeVoiceConfig:
    stt_enabled: bool = True
    stt_provider: str = "deepgram"
    stt_api_key: str = "k"
    stt_model: str = "nova-3"
    stt_language: str | None = "en"
    tts_mode: str = "always"
    tts_provider: str = "edge"
    tts_api_key: str = ""
    tts_base_url: str = ""
    tts_voice: str = "en-US-GuyNeural"


def make_bridge(ws: AsyncMock | None = None, *, stt_language: str | None = "en") -> VoiceAgentBridge:
    mock_ws = ws or AsyncMock()
    mock_ws.send_text = AsyncMock()
    mock_ws.send_bytes = AsyncMock()
    return VoiceAgentBridge(
        _ws=mock_ws,
        _voice_config=cast(VoiceConfig, FakeVoiceConfig(stt_language=stt_language)),
        _agent_id="test-agent",
        _chat_id="test-chat",
    )
