"""Live E2E: every sentence of a voice reply is spoken, however short it is.

The speech synthesizer skips a text shorter than ten characters, and the voice bridge hands it one sentence at a time, so a reply
of short sentences ("好的。") reached the page as text and was never said aloud. A Chinese sentence has few characters, so a
Chinese session meets it most often.

Real: the backend process and its database, the voice session WebSocket in Agent Bridge mode, the local faster-whisper model on
real speech (a system voice), the model of ``.env.test`` and the bridge's splitting of the reply into sentences and its calls to
the synthesizer. Stand-ins: the text-to-speech engine (a local Voicebox-protocol server that records what the bridge asks to be
spoken) and the listener (this module reads the socket frames).

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_voice_short_sentence_live_e2e.py
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
import websockets
from cdp_chat.support import put_config_value

from app.channels.voice.tts.common import _MIN_TEXT_LENGTH
from tests.support.chrome_mcp_e2e import get_e2e_api_url
from tests.support.e2e_runtime_guard import e2e_lease_heartbeat_loop
from tests.support.spoken_audio import SPOKEN_WORDS_ZH, synthesize_speech_zh, whisper_base_model_cached
from tests.support.voice_live_chat import create_agent_chat, prepare_voice_backend
from tests.support.voicebox_capture import VoiceboxCapture

_SPEECH_CHUNK_BYTES = 64 * 1024
# The turn ends with ``agent_done``: one model call, the speech recognition before it and a loaded host on top.
_TURN_ENDS_WITHIN_SEC = 180.0
# A sentence is asked of the synthesizer as the reply streams; the last ones come just after ``agent_done``.
_SPOKEN_WITHIN_SEC = 15.0
_TURN_ENDED = frozenset({"agent_done", "agent_error"})


@pytest.fixture(autouse=True)
def _seal_live_http_bootstrap(_chrome_e2e_item_runtime: object | None) -> None:
    """No page is ever opened (the test speaks HTTP and one WebSocket), so the bootstrap phase has nothing left to wait for."""
    _ = _chrome_e2e_item_runtime
    try:
        from e2e_session_runtime.lifecycle import complete_bootstrap_phase

        complete_bootstrap_phase(phase_label="live_http_no_browser")
    except ImportError:
        pass


async def _speak_and_hear_the_reply(api: str, config: dict[str, object], wav: bytes) -> list[dict[str, object]]:
    """Speak one utterance and read the socket's frames until the turn has ended."""
    frames: list[dict[str, object]] = []
    ws_url = api.replace("http://", "ws://", 1) + "/api/v1/ws/voice/session"
    async with websockets.connect(ws_url, max_size=None, open_timeout=30) as ws:
        await ws.send(json.dumps(config))
        for start in range(0, len(wav), _SPEECH_CHUNK_BYTES):
            await ws.send(wav[start : start + _SPEECH_CHUNK_BYTES])
        await ws.send(json.dumps({"type": "end_utterance"}))
        async with asyncio.timeout(_TURN_ENDS_WITHIN_SEC):
            async for message in ws:
                if not isinstance(message, str):
                    continue
                frame = json.loads(message)
                frames.append(frame)
                if frame.get("type") in _TURN_ENDED:
                    break
    return frames


def _wait_until_spoken(capture: VoiceboxCapture, sentences: list[str]) -> list[str]:
    """What the synthesizer was asked to speak, once it holds every sentence of the reply or the wait is over."""
    deadline = time.monotonic() + _SPOKEN_WITHIN_SEC
    spoken = list(capture.spoken)
    while time.monotonic() < deadline and not all(any(s in line for line in spoken) for s in sentences):
        time.sleep(1.0)
        spoken = list(capture.spoken)
    return spoken


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_chinese_reply_of_one_short_sentence_is_spoken(tmp_path: Path) -> None:
    wav = synthesize_speech_zh(tmp_path / "speech.wav")
    if wav is None or not whisper_base_model_cached():
        pytest.skip("needs a system speech synthesizer (`say`) and the cached faster-whisper base model")

    api = get_e2e_api_url()
    prepare_voice_backend(api)
    agent_id, chat_id = create_agent_chat(
        api,
        "Whatever the user says, answer with exactly these three characters and nothing else: 好的。 Use no tools.",
        name="Voice short sentence",
    )

    with VoiceboxCapture() as capture, e2e_lease_heartbeat_loop():
        put_config_value(
            "voice",
            {
                "sttEnabled": True,
                "sttProvider": "local",
                "sttLocalModel": "base",
                "sttLanguage": "zh",
                "ttsMode": "always",
                "ttsProvider": "voicebox",
                "ttsBaseUrl": capture.base_url,
            },
            api_url=api,
        )
        config: dict[str, object] = {
            "type": "config",
            "mode": "agent_bridge",
            "agent_id": agent_id,
            "chat_id": chat_id,
            "keyterms": [],
        }
        frames = asyncio.run(_speak_and_hear_the_reply(api, config, wav))
        reply = [str(f["text"]).strip() for f in frames if f.get("type") == "agent_response" and str(f.get("text", "")).strip()]
        spoken = _wait_until_spoken(capture, reply)

    transcript = next((str(f.get("text", "")) for f in frames if f.get("type") == "stt_final"), "")
    assert all(word in transcript for word in SPOKEN_WORDS_ZH), f"speech recognition lost the request: {transcript!r}"
    assert not any(f.get("type") == "agent_error" for f in frames), f"the turn ended in an error: {frames}"
    assert reply and all(len(sentence) < _MIN_TEXT_LENGTH for sentence in reply), (
        f"the agent did not answer in short sentences, so the synthesizer's floor was not exercised: {reply}"
    )
    for sentence in reply:
        assert any(sentence in line for line in spoken), f"the reply {sentence!r} reached the page but was never spoken: {spoken}"
