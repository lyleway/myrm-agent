"""[INPUT]
- .common (POS: _TranscriptEntry)

[OUTPUT]
- VoiceBridgeHost

[POS]
The session state and the cross-mixin methods of the voice agent bridge, declared once for the type checker. The four mixins
build on it; ``VoiceAgentBridge`` supplies the state as dataclass fields (same names, same types) and the methods through
the mixins. Nothing here exists at runtime except the class itself.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import WebSocket
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

    from app.ai_agents.agents import GeneralAgentParams
    from app.channels.types import VoiceConfig

    from .common import _TranscriptEntry


class VoiceBridgeHost:
    _ws: WebSocket
    _voice_config: VoiceConfig
    _agent_id: str | None
    _chat_id: str | None
    _ws_send_lock: asyncio.Lock
    _closed: bool
    _cancel_token: CancellationToken | None
    _current_turn: str | None
    _transcript: list[_TranscriptEntry]
    _tts_cancel_event: asyncio.Event
    _speech_interrupted_at: float | None
    _stop_spoken_turn: str | None

    if TYPE_CHECKING:
        # Each is implemented by one mixin and called from another; the signature is written here once. The block is
        # type-checker only, so a declaration can never shadow the implementation in the host's MRO.
        async def _send_json(self, data: dict[str, object]) -> None: ...
        async def _stream_tts_segment(self, text: str, turn_id: str) -> None: ...
        async def _speak_fallback(self) -> None: ...
        async def _tts_working_hint(self) -> None: ...
        def _take_speech_interrupted(self) -> str: ...
        def _is_fast_lane_query(self, query: str, params: GeneralAgentParams) -> bool: ...
        async def _handle_approval_required(self, event: dict[str, object], turn_id: str) -> None: ...
        async def _build_agent_params(self, query: str) -> GeneralAgentParams | None: ...
        async def _consume_fast_lane_stream(
            self, params: GeneralAgentParams, cancel_token: CancellationToken, turn_id: str
        ) -> tuple[str, bool]: ...
        async def _consume_agent_stream_supervised(
            self, params: GeneralAgentParams, cancel_token: CancellationToken, turn_id: str, effective_query: str
        ) -> tuple[str, bool]: ...
