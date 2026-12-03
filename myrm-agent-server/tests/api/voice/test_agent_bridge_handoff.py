"""Voice agent bridge: a turn that outlives the supervisor is handed to a background task.

Covers:
  - a handed-off turn: the task is dispatched first, the user is told once, and the turn ends on that notice with no
    failure speech and no ``agent_error``; the task asks for the saved approval policy and carries the session's locale
  - a turn that could not be handed off (no handler, or the spawn raises) ends in the failure fallback, spoken once,
    without the claim that the work moved to the background
  - a turn that finishes in time, a cancelled turn, and a long turn of a session bound to no chat (a task tells the
    user through a chat, so there is none to hand to) hand nothing over
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

from app.api.voice.agent_bridge import VoiceAgentBridge
from app.api.voice.agent_bridge.common import (
    _FALLBACK_EN,
    _FALLBACK_ZH,
    _HANDOFF_HINT_EN,
    _HANDOFF_HINT_ZH,
)
from app.api.voice.agent_bridge.common import logger as bridge_logger
from tests.support.voice_bridge import make_bridge

_AgentStream = Callable[[object, CancellationToken, str], Awaitable[tuple[str, bool]]]


@dataclass(frozen=True, slots=True)
class _Turn:
    """What one voice turn said and sent to the page."""

    spoken: list[str]
    frames: list[dict[str, object]]

    @property
    def frame_types(self) -> list[str]:
        return [str(frame["type"]) for frame in self.frames]


def _frames_sent(bridge: VoiceAgentBridge) -> list[dict[str, object]]:
    """The JSON frames the bridge sent to the page, in order."""
    ws = cast(AsyncMock, bridge._ws)
    return [json.loads(call.args[0]) for call in ws.send_text.await_args_list]


def _handler(task_id: str = "task-12345") -> AsyncMock:
    handler = AsyncMock()
    handler.spawn_background = AsyncMock(return_value=task_id)
    return handler


async def _run_slow_turn(
    bridge: VoiceAgentBridge,
    handler: AsyncMock | None,
    tts: AsyncMock | None = None,
    agent_stream: _AgentStream | None = None,
) -> _Turn:
    """Run one voice turn whose agent outlives the supervisor timeout; ``tts`` records what is spoken.

    The agent runs until the supervisor cancels it, unless ``agent_stream`` stands in for it.
    """
    speak = tts or AsyncMock()
    mock_params = MagicMock()
    mock_params.agent_skill_ids = []
    mock_params.subagent_ids = None

    async def slow_until_cancelled(params: object, cancel_token: CancellationToken, turn_id: str) -> tuple[str, bool]:
        # Like the real stream, a long agent run ends once the supervisor cancels its token.
        while not cancel_token.is_cancelled:
            await asyncio.sleep(0.01)
        return "", False

    with (
        patch("app.api.voice.agent_bridge.streams._VOICE_SUPERVISOR_TIMEOUT_S", 0.05),
        patch.object(bridge, "_build_agent_params", return_value=mock_params),
        patch.object(bridge, "_is_fast_lane_query", return_value=False),
        patch.object(bridge, "_tts_working_hint", new_callable=AsyncMock),
        patch.object(bridge, "_consume_agent_stream", side_effect=agent_stream or slow_until_cancelled),
        patch.object(bridge, "_stream_tts_segment", speak),
        patch("app.core.channel_bridge.setup.get_background_task_handler", return_value=handler),
    ):
        await bridge.handle_stt_final("帮我做一个长耗时分析")

    return _Turn(spoken=[call.args[0] for call in speak.await_args_list], frames=_frames_sent(bridge))


class TestHandedOffTurn:
    @pytest.mark.asyncio
    async def test_the_turn_ends_on_the_handoff_notice_without_a_failure(self) -> None:
        bridge = make_bridge()

        turn = await _run_slow_turn(bridge, _handler())

        assert turn.spoken == [_HANDOFF_HINT_EN]
        assert turn.frame_types == ["agent_thinking", "stt_final", "agent_response", "agent_done"]
        assert turn.frames[2] == {
            "type": "agent_response",
            "text": _HANDOFF_HINT_EN,
            "turn_id": turn.frames[0]["turn_id"],
            "done": True,
            "handoff_background": True,
        }
        # The notice is what the assistant said this turn, so the next turn sees it in the transcript.
        assert [(entry.role, entry.text) for entry in bridge._transcript] == [
            ("user", "帮我做一个长耗时分析"),
            ("assistant", _HANDOFF_HINT_EN),
        ]
        assert bridge._current_turn is None

    @pytest.mark.asyncio
    async def test_the_task_is_dispatched_before_the_user_is_told_it_runs(self) -> None:
        """The notice promises a message when the work finishes, which holds only once a task exists."""
        bridge = make_bridge()
        handler = _handler()
        tts = AsyncMock()
        order = MagicMock()
        order.attach_mock(handler.spawn_background, "spawn")
        order.attach_mock(tts, "speak")

        await _run_slow_turn(bridge, handler, tts)

        assert [name for name, *_ in order.mock_calls if name in ("spawn", "speak")] == ["spawn", "speak"]

    @pytest.mark.asyncio
    async def test_the_task_asks_for_the_saved_approval_policy(self) -> None:
        bridge = make_bridge()
        handler = _handler()

        await _run_slow_turn(bridge, handler)

        handler.spawn_background.assert_awaited_once()
        # The handed-over turn is judged under the saved approval policy, as the turn it continues was.
        assert handler.spawn_background.await_args.kwargs.get("inherit_approval_policy") is True

    @pytest.mark.asyncio
    async def test_the_task_reports_to_the_chat_of_the_session(self) -> None:
        """The web chat notice finds the chat by this id, so the task carries the session's own."""
        bridge = make_bridge()
        handler = _handler()

        await _run_slow_turn(bridge, handler)

        dispatched = handler.spawn_background.await_args.args[0]
        assert (dispatched.chat_id, dispatched.sender_id) == ("test-chat", "test-chat")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("stt_language", "locale", "notice"),
        [("en", "en", _HANDOFF_HINT_EN), ("zh-CN", "zh-CN", _HANDOFF_HINT_ZH)],
    )
    async def test_the_task_and_the_spoken_notice_share_the_session_language(
        self, stt_language: str, locale: str, notice: str
    ) -> None:
        """The task's chat notices follow the language the user was just spoken to in."""
        bridge = make_bridge(stt_language=stt_language)
        handler = _handler()

        turn = await _run_slow_turn(bridge, handler)

        assert turn.spoken == [notice]
        dispatched = handler.spawn_background.await_args.args[0]
        assert dispatched.metadata == {"locale": locale}


class TestTurnThatCouldNotBeHandedOff:
    @pytest.mark.asyncio
    async def test_without_a_background_handler_the_user_hears_the_failure_once(self, caplog: pytest.LogCaptureFixture) -> None:
        bridge = make_bridge()

        with caplog.at_level(logging.WARNING, logger=bridge_logger.name):
            turn = await _run_slow_turn(bridge, None)

        assert "Background task handler not available for voice handoff" in caplog.text
        assert turn.spoken == [_FALLBACK_EN]
        assert turn.frame_types == ["agent_thinking", "stt_final", "agent_error", "agent_done"]
        assert bridge._current_turn is None

    @pytest.mark.asyncio
    async def test_a_failed_spawn_leaves_the_user_one_failure_and_no_claim_of_background_work(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A spawn that raises (e.g. the concurrency limit) is logged; the user is not told the work moved."""
        bridge = make_bridge()
        handler = AsyncMock()
        handler.spawn_background = AsyncMock(side_effect=RuntimeError("Maximum concurrent background tasks reached (5)."))

        with caplog.at_level(logging.ERROR, logger=bridge_logger.name):
            turn = await _run_slow_turn(bridge, handler)

        handler.spawn_background.assert_awaited_once()
        assert "Failed to spawn background task for voice turn" in caplog.text
        assert turn.spoken == [_FALLBACK_EN]
        assert turn.frame_types == ["agent_thinking", "stt_final", "agent_error", "agent_done"]
        assert bridge._current_turn is None

    @pytest.mark.asyncio
    async def test_the_failure_is_spoken_in_the_session_language(self) -> None:
        bridge = make_bridge(stt_language="zh-CN")

        turn = await _run_slow_turn(bridge, None)

        assert turn.spoken == [_FALLBACK_ZH]


class TestTurnThatHandsNothingOver:
    @pytest.mark.asyncio
    async def test_a_turn_that_ends_in_time_is_not_handed_off(self) -> None:
        bridge = make_bridge()
        handler = _handler()
        mock_params = MagicMock()
        mock_params.agent_skill_ids = []
        mock_params.subagent_ids = None

        with (
            patch.object(bridge, "_build_agent_params", return_value=mock_params),
            patch.object(bridge, "_is_fast_lane_query", return_value=False),
            patch.object(bridge, "_tts_working_hint", new_callable=AsyncMock),
            patch.object(bridge, "_consume_agent_stream", new_callable=AsyncMock, return_value=("All done.", False)),
            patch("app.core.channel_bridge.setup.get_background_task_handler", return_value=handler),
        ):
            await bridge.handle_stt_final("quick one")

        handler.spawn_background.assert_not_awaited()
        sent = [frame["type"] for frame in _frames_sent(bridge)]
        assert sent == ["agent_thinking", "stt_final", "agent_done"]
        assert bridge._transcript[-1].text == "All done."

    @pytest.mark.asyncio
    @pytest.mark.parametrize("no_chat", [None, ""])
    async def test_a_session_bound_to_no_chat_runs_a_long_turn_to_its_end(self, no_chat: str | None) -> None:
        """A task tells the user through a chat; with none the turn stays here, uncancelled, and ends with its own answer."""
        bridge = make_bridge()
        bridge._chat_id = no_chat
        handler = _handler()
        cancelled_when_it_ended: list[bool] = []

        async def outlives_the_supervisor(params: object, cancel_token: CancellationToken, turn_id: str) -> tuple[str, bool]:
            await asyncio.sleep(0.15)
            cancelled_when_it_ended.append(cancel_token.is_cancelled)
            return "Finished here.", False

        turn = await _run_slow_turn(bridge, handler, agent_stream=outlives_the_supervisor)

        handler.spawn_background.assert_not_awaited()
        assert cancelled_when_it_ended == [False]
        assert _HANDOFF_HINT_EN not in turn.spoken
        assert "agent_error" not in turn.frame_types
        assert bridge._transcript[-1].text == "Finished here."

    @pytest.mark.asyncio
    async def test_a_cancelled_turn_takes_its_agent_task_down_without_a_handoff(self) -> None:
        """A turn cancelled while the supervisor waits cancels the agent task and hands nothing over."""
        bridge = make_bridge()
        agent_started = asyncio.Event()
        agent_cancelled = asyncio.Event()

        async def blocked_stream(*args: object, **kwargs: object) -> tuple[str, bool]:
            agent_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                agent_cancelled.set()
                raise
            return "", False

        mock_handler = AsyncMock()
        with (
            patch.object(bridge, "_consume_agent_stream", side_effect=blocked_stream),
            patch("app.core.channel_bridge.setup.get_background_task_handler", return_value=mock_handler),
        ):
            supervised = asyncio.create_task(
                bridge._consume_agent_stream_supervised(MagicMock(), CancellationToken(), "turn-1", "a query")
            )
            await agent_started.wait()
            supervised.cancel()
            with pytest.raises(asyncio.CancelledError):
                await supervised
            await asyncio.wait_for(agent_cancelled.wait(), timeout=1.0)

        mock_handler.spawn_background.assert_not_awaited()
