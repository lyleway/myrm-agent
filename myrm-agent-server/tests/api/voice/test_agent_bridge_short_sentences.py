"""What the voice bridge sends to the speech synthesizer: every sentence with a word, nothing else.

The synthesizer skips short text by default, and the bridge speaks a reply one sentence at a time, so without its own
floor a reply made of short sentences ("好的。", "Done.") would never be heard. The real synthesizer runs here; only
the speech provider behind it is faked.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from unittest.mock import patch

import pytest

from app.api.voice.agent_bridge import _extract_speakable_segments, common
from tests.support.voice_bridge import make_bridge

_TURN = "turn-1"
_PROVIDERS = "app.channels.voice.tts.providers._STREAM_PROVIDERS"


async def _speak(sentences: list[str]) -> tuple[list[str], list[str]]:
    """Run ``sentences`` through the bridge's TTS segment path; return the frame types sent and the texts synthesized."""
    bridge = make_bridge()
    bridge._current_turn = _TURN
    frames: list[str] = []
    synthesized: list[str] = []

    async def provider(text: str, config: object) -> AsyncGenerator[bytes]:
        del config
        synthesized.append(text)
        yield text.encode()

    async def capture(payload: dict[str, object]) -> None:
        frames.append(str(payload["type"]))

    with patch.dict(_PROVIDERS, {"edge": provider}), patch.object(bridge, "_send_json", side_effect=capture):
        for sentence in sentences:
            await bridge._stream_tts_segment(sentence, _TURN)
    return frames, synthesized


class TestShortSentences:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("sentence", ["好的。", "Done.", "嗯", "42。"])
    async def test_a_short_sentence_is_spoken(self, sentence: str) -> None:
        frames, synthesized = await _speak([sentence])
        assert frames == ["tts_start", "tts_end"]
        assert synthesized == [sentence]

    @pytest.mark.asyncio
    async def test_a_reply_of_short_sentences_is_spoken_in_full(self) -> None:
        segments, remaining = _extract_speakable_segments("好的，已经记下了。我明天提醒你。")
        assert [len(segment) for segment in segments] == [9, 7]
        assert remaining == ""
        frames, synthesized = await _speak(segments)
        assert synthesized == segments
        assert frames == ["tts_start", "tts_end"] * 2


class TestFragmentsWithoutAWord:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("fragment", ["。", "…", "!?", " - ", "😀"])
    async def test_a_fragment_without_a_word_is_not_synthesized(self, fragment: str) -> None:
        frames, synthesized = await _speak([fragment])
        assert frames == []
        assert synthesized == []


class TestFixedPhrases:
    @pytest.mark.asyncio
    async def test_every_phrase_the_bridge_speaks_on_its_own_is_spoken(self) -> None:
        phrases = {
            name: text
            for name, text in vars(common).items()
            if name.endswith(("_HINT_ZH", "_HINT_EN", "_FALLBACK_ZH", "_FALLBACK_EN"))
        }
        assert len(phrases) >= 10, f"the phrase constants were not found: {sorted(phrases)}"
        _, synthesized = await _speak(list(phrases.values()))
        assert synthesized == list(phrases.values())
