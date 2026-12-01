"""Voice agent bridge: agent params assembly and the fast lane with its supervisor.

Covers:
  - VoiceAgentBridge._build_agent_params: web fetch gate
  - VoiceAgentBridge fast lane: query classification, no working hint, the unterminated tail is spoken, a newer turn
    stops the stream, fallback
  - VoiceAgentBridge supervisor: handoff on timeout (the handed-over task asks for the saved approval policy; a missing
    handler or a failed spawn leaves the turn intact), a cancelled turn takes its agent task down with it
"""

from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

from app.api.voice.agent_bridge import VoiceAgentBridge
from app.api.voice.agent_bridge.common import logger as bridge_logger
from tests.support.voice_bridge import make_bridge


class TestBuildAgentParamsWebFetchGate:
    """Voice bridge must honor Agent Security net_fetch like Web/Channel."""

    @pytest.mark.asyncio
    async def test_enable_web_fetch_false_when_profile_omits_net_fetch(self) -> None:
        from app.core.types import ModelConfig
        from app.services.agent.profile.profile_resolver import ResolvedAgentProfile

        bridge = make_bridge()
        profile = ResolvedAgentProfile(
            agent_id="restricted-agent",
            skill_ids=(),
            mcp_ids=(),
            enabled_builtin_tools=("file_read",),
            security_overrides={"capabilities": ["file_read"]},
        )
        mock_configs = MagicMock()
        mock_configs.model_cfg = ModelConfig(model="test/model", api_key="test-key")
        mock_configs.providers_dict = {}
        mock_configs.retrieval_dict = {}
        mock_configs.mcp_dict = {}
        mock_configs.search_cfg = None
        mock_configs.personal_settings_dict = {}
        mock_configs.security_config_dict = None

        with (
            patch(
                "app.core.channel_bridge.config_loader.load_user_configs",
                new_callable=AsyncMock,
                return_value=mock_configs,
            ),
            patch(
                "app.services.agent.profile.profile_resolver.get_agent_profile_resolver",
            ) as mock_get_resolver,
            patch(
                "app.core.channel_bridge.config_parsers.verify_search_service_available",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_fallback_model_configs",
                return_value=(None, None),
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_lite_model_config",
                return_value=None,
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_retrieval_models",
                return_value=(None, None),
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_mcp_configs",
                return_value=None,
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_user_instructions",
                return_value="",
            ),
        ):
            mock_resolver = MagicMock()
            mock_resolver.resolve = AsyncMock(return_value=profile)
            mock_get_resolver.return_value = mock_resolver

            params = await bridge._build_agent_params("read https://example.com")

        assert params is not None
        assert params.enable_web_fetch is False
        assert params.agent_security_raw == {"capabilities": ["file_read"]}

    @pytest.mark.asyncio
    async def test_enable_web_fetch_true_when_no_security_overrides(self) -> None:
        from app.core.types import ModelConfig
        from app.services.agent.profile.profile_resolver import ResolvedAgentProfile

        bridge = make_bridge()
        profile = ResolvedAgentProfile(
            agent_id="default-agent",
            skill_ids=(),
            mcp_ids=(),
            enabled_builtin_tools=("file_read", "web_search"),
        )
        mock_configs = MagicMock()
        mock_configs.model_cfg = ModelConfig(model="test/model", api_key="test-key")
        mock_configs.providers_dict = {}
        mock_configs.retrieval_dict = {}
        mock_configs.mcp_dict = {}
        mock_configs.search_cfg = None
        mock_configs.personal_settings_dict = {}
        mock_configs.security_config_dict = None

        with (
            patch(
                "app.core.channel_bridge.config_loader.load_user_configs",
                new_callable=AsyncMock,
                return_value=mock_configs,
            ),
            patch(
                "app.services.agent.profile.profile_resolver.get_agent_profile_resolver",
            ) as mock_get_resolver,
            patch(
                "app.core.channel_bridge.config_parsers.verify_search_service_available",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_fallback_model_configs",
                return_value=(None, None),
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_lite_model_config",
                return_value=None,
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_retrieval_models",
                return_value=(None, None),
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_mcp_configs",
                return_value=None,
            ),
            patch(
                "app.core.channel_bridge.config_parsers.extract_user_instructions",
                return_value="",
            ),
        ):
            mock_resolver = MagicMock()
            mock_resolver.resolve = AsyncMock(return_value=profile)
            mock_get_resolver.return_value = mock_resolver

            params = await bridge._build_agent_params("hello")

        assert params is not None
        assert params.enable_web_fetch is True
        assert params.agent_security_raw is None


async def _run_slow_turn(bridge: VoiceAgentBridge, handler: AsyncMock | None) -> AsyncMock:
    """Run one voice turn whose agent outlives the supervisor timeout; returns the TTS mock the handoff hint goes through."""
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
        patch.object(bridge, "_consume_agent_stream", side_effect=slow_until_cancelled),
        patch.object(bridge, "_stream_tts_segment", new_callable=AsyncMock) as mock_stream_tts,
        patch("app.core.channel_bridge.setup.get_background_task_handler", return_value=handler),
    ):
        await bridge.handle_stt_final("帮我做一个长耗时分析")
    return mock_stream_tts


class TestVoiceFastLaneAndSupervisor:
    """Tests for Voice Fast Lane quick response and 15s supervisor handoff."""

    def test_is_fast_lane_query_simple_greeting(self) -> None:
        bridge = make_bridge()
        mock_params = MagicMock()
        mock_params.agent_skill_ids = []
        mock_params.subagent_ids = None

        assert bridge._is_fast_lane_query("你好", mock_params) is True
        assert bridge._is_fast_lane_query("hello", mock_params) is True
        assert bridge._is_fast_lane_query("thanks", mock_params) is True

    def test_is_fast_lane_query_complex_rejected(self) -> None:
        bridge = make_bridge()
        mock_params = MagicMock()
        mock_params.agent_skill_ids = []
        mock_params.subagent_ids = None

        # Complex query with coding/reasoning/tools
        assert bridge._is_fast_lane_query("帮我重构一下这段代码并执行测试", mock_params) is False
        assert bridge._is_fast_lane_query("prove the pythagorean theorem step by step", mock_params) is False

    def test_is_fast_lane_query_skills_rejected(self) -> None:
        bridge = make_bridge()
        mock_params = MagicMock()
        mock_params.agent_skill_ids = ["skill-1"]
        mock_params.subagent_ids = None

        # Even simple greetings with active skills bypass fast lane
        assert bridge._is_fast_lane_query("你好", mock_params) is False

    @pytest.mark.asyncio
    async def test_fast_lane_execution_skips_working_hint(self) -> None:
        bridge = make_bridge()
        mock_params = MagicMock()
        mock_params.agent_skill_ids = []
        mock_params.subagent_ids = None

        async def fake_fast_stream(params: object, cancel_token: object) -> AsyncIterator[dict[str, object]]:
            yield {"type": "message", "data": "你好！有什么我可以帮你的？"}

        with (
            patch.object(bridge, "_build_agent_params", return_value=mock_params),
            patch.object(bridge, "_is_fast_lane_query", return_value=True),
            patch.object(bridge, "_tts_working_hint", new_callable=AsyncMock) as mock_hint,
            patch.object(bridge, "_stream_tts_segment", new_callable=AsyncMock) as mock_stream_tts,
            patch(
                "app.services.agent.stream_session.stream_lane_factory.create_fast_lane_stream",
                side_effect=fake_fast_stream,
            ),
        ):
            await bridge.handle_stt_final("你好")

        # Working hint must NOT be called for fast lane!
        mock_hint.assert_not_called()
        mock_stream_tts.assert_called()
        assert len(bridge._transcript) == 2
        assert bridge._transcript[0].text == "你好"
        assert bridge._transcript[1].text == "你好！有什么我可以帮你的？"

    @pytest.mark.asyncio
    async def test_fast_lane_speaks_the_unterminated_tail(self) -> None:
        """Text still waiting for a sentence end when the stream finishes is spoken, not dropped."""
        bridge = make_bridge()
        mock_params = MagicMock()

        async def fake_fast_stream(params: object, cancel_token: object) -> AsyncIterator[dict[str, object]]:
            yield {"type": "message", "data": "Hi there"}

        with (
            patch.object(bridge, "_build_agent_params", return_value=mock_params),
            patch.object(bridge, "_is_fast_lane_query", return_value=True),
            patch.object(bridge, "_stream_tts_segment", new_callable=AsyncMock) as mock_stream_tts,
            patch(
                "app.services.agent.stream_session.stream_lane_factory.create_fast_lane_stream",
                side_effect=fake_fast_stream,
            ),
        ):
            await bridge.handle_stt_final("hello")

        mock_stream_tts.assert_awaited_once_with("Hi there", ANY)
        assert bridge._transcript[1].text == "Hi there"

    @pytest.mark.asyncio
    async def test_fast_lane_stops_when_a_newer_turn_took_over(self) -> None:
        """The user spoke again mid-stream: the stale answer is not spoken."""
        bridge = make_bridge()
        mock_params = MagicMock()

        async def fake_fast_stream(params: object, cancel_token: object) -> AsyncIterator[dict[str, object]]:
            bridge._current_turn = "newer-turn"
            yield {"type": "message", "data": "A stale answer."}

        with (
            patch.object(bridge, "_build_agent_params", return_value=mock_params),
            patch.object(bridge, "_is_fast_lane_query", return_value=True),
            patch.object(bridge, "_stream_tts_segment", new_callable=AsyncMock) as mock_stream_tts,
            patch(
                "app.services.agent.stream_session.stream_lane_factory.create_fast_lane_stream",
                side_effect=fake_fast_stream,
            ),
        ):
            await bridge.handle_stt_final("hello")

        mock_stream_tts.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_supervisor_handoff_on_timeout(self) -> None:
        bridge = make_bridge()
        mock_handler = AsyncMock()
        mock_handler.spawn_background = AsyncMock(return_value="task-12345")

        mock_stream_tts = await _run_slow_turn(bridge, mock_handler)

        mock_handler.spawn_background.assert_awaited_once()
        # The handed-over turn is judged under the saved approval policy, as the turn it continues was.
        assert mock_handler.spawn_background.await_args.kwargs.get("inherit_approval_policy") is True
        mock_stream_tts.assert_called()

    @pytest.mark.asyncio
    async def test_supervisor_handoff_without_a_background_handler_ends_the_turn(self, caplog: pytest.LogCaptureFixture) -> None:
        """Nothing can take the work: the gap is logged and the turn still ends cleanly."""
        bridge = make_bridge()

        with caplog.at_level(logging.WARNING, logger=bridge_logger.name):
            await _run_slow_turn(bridge, None)

        assert "Background task handler not available for voice handoff" in caplog.text
        assert bridge._current_turn is None

    @pytest.mark.asyncio
    async def test_supervisor_handoff_survives_a_failed_spawn(self, caplog: pytest.LogCaptureFixture) -> None:
        """A background spawn that raises (e.g. the concurrency limit) is logged and does not break the turn."""
        bridge = make_bridge()
        mock_handler = AsyncMock()
        mock_handler.spawn_background = AsyncMock(side_effect=RuntimeError("Maximum concurrent background tasks reached (5)."))

        with caplog.at_level(logging.ERROR, logger=bridge_logger.name):
            await _run_slow_turn(bridge, mock_handler)

        mock_handler.spawn_background.assert_awaited_once()
        assert "Failed to spawn background task for voice turn" in caplog.text
        assert bridge._current_turn is None

    @pytest.mark.asyncio
    async def test_cancelled_turn_takes_its_agent_task_down_without_a_handoff(self) -> None:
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

    @pytest.mark.asyncio
    async def test_fast_lane_fallback_self_healing(self) -> None:
        """If fast lane stream fails without output, fallback to full agent stream."""
        bridge = make_bridge()
        mock_params = MagicMock()
        mock_params.agent_skill_ids = []
        mock_params.subagent_ids = None

        async def failing_fast_stream(params: object, cancel_token: object) -> AsyncIterator[dict[str, object]]:
            raise RuntimeError("Fast lane provider boom")
            yield {}  # make it a generator

        with (
            patch.object(bridge, "_build_agent_params", return_value=mock_params),
            patch.object(bridge, "_is_fast_lane_query", return_value=True),
            patch.object(bridge, "_tts_working_hint", new_callable=AsyncMock),
            patch.object(
                bridge, "_consume_agent_stream", new_callable=AsyncMock, return_value=("Recovered full text.", False)
            ) as mock_full_stream,
            patch(
                "app.services.agent.stream_session.stream_lane_factory.create_fast_lane_stream",
                side_effect=failing_fast_stream,
            ),
        ):
            await bridge.handle_stt_final("hello")

        mock_full_stream.assert_awaited_once()
        assert len(bridge._transcript) == 2
        assert bridge._transcript[1].text == "Recovered full text."
