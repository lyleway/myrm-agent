"""[INPUT]
- .common (POS: shared types and constants)
- .host (POS: the declared session state and cross-mixin methods)

[OUTPUT]
- TtsMixin

[POS]
Voice bridge mixin: TTS segment streaming and interruption bookkeeping.
"""

from __future__ import annotations

import time

from .common import (
    _FALLBACK_EN,
    _FALLBACK_ZH,
    _INTERRUPT_TTL_S,
    _SPEECH_INTERRUPTED_NOTE,
    _SPOKEN_MIN_CHARS,
    _WORKING_HINT_EN,
    _WORKING_HINT_ZH,
    logger,
    speaks_chinese,
)
from .host import VoiceBridgeHost


def _has_speakable_text(text: str) -> bool:
    """Whether ``text`` holds a letter, a digit or a CJK character; punctuation and symbols alone make no sound."""
    return any(char.isalnum() for char in text)


class TtsMixin(VoiceBridgeHost):
    async def _stream_tts_segment(self, text: str, turn_id: str) -> None:
        """Stream a single TTS segment to the client; a fragment with no word in it is not sent."""
        if not _has_speakable_text(text) or self._tts_cancel_event.is_set() or self._current_turn != turn_id:
            return

        from app.channels.voice.tts import synthesize_stream

        try:
            from fastapi import WebSocketDisconnect

            await self._send_json({"type": "tts_start"})
            async for chunk in synthesize_stream(text, self._voice_config, min_chars=_SPOKEN_MIN_CHARS):
                if self._tts_cancel_event.is_set() or self._current_turn != turn_id:
                    break
                try:
                    async with self._ws_send_lock:
                        await self._ws.send_bytes(chunk)
                except (WebSocketDisconnect, RuntimeError):
                    self._closed = True
                    break
            await self._send_json({"type": "tts_end"})
        except Exception:
            logger.warning("Voice bridge TTS segment error", exc_info=True)

    async def _tts_working_hint(self) -> None:
        """Speak a brief working hint while Agent processes."""
        hint = _WORKING_HINT_ZH if speaks_chinese(self._voice_config.stt_language) else _WORKING_HINT_EN
        await self._stream_tts_segment(hint, self._current_turn or "")

    async def _speak_fallback(self) -> None:
        """Speak a fallback message when Agent fails."""
        msg = _FALLBACK_ZH if speaks_chinese(self._voice_config.stt_language) else _FALLBACK_EN
        await self._stream_tts_segment(msg, self._current_turn or "")
        await self._send_json({"type": "agent_error", "message": "Agent execution failed"})

    def cancel_tts(self) -> None:
        """Signal TTS cancellation (barge-in) and mark interrupted latch."""
        self._tts_cancel_event.set()
        self._speech_interrupted_at = time.monotonic()

    def _take_speech_interrupted(self) -> str:
        """Consume the interrupted latch if within TTL; return note prefix or empty."""
        at = self._speech_interrupted_at
        self._speech_interrupted_at = None
        if at is not None and (time.monotonic() - at) < _INTERRUPT_TTL_S:
            return _SPEECH_INTERRUPTED_NOTE + "\n"
        return ""
