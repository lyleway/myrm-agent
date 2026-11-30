"""Voice bridge: the saved security config reaches the first turn of a voice chat.

A voice turn is assembled by ``VoiceAgentBridge._build_agent_params`` and run by the production factory, builder and stream
pipeline, so the policy and the approval frame are the ones the page would be handed. Only the model (scripted) and the
settings store (a stand-in loader) are replaced.

An agent applies the policy its build was given once more when it first runs, after the per-turn reload. A voice turn whose
params carry no saved config therefore runs the first turn of every chat under the default policy: the default countdown
seconds, no saved YOLO choice and no saved command denylist.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from myrm_agent_harness.agent.security.types import SecurityConfig

from app.ai_agents.agent_params import GeneralAgentParams
from app.ai_agents.agents import AgentFactory
from app.ai_agents.general_agent.agent import GeneralAgent
from app.ai_agents.general_agent.stream_pipeline import execute_stream_pipeline
from app.core.channel_bridge.config_loader import UserConfigs
from app.core.types import ModelConfig
from app.platform_utils import _reset_checkpointer_for_testing, set_checkpointer
from app.services.agent.execution_cache import ExecutionMode, finalize_agent_session, get_execution_cache
from tests.support.voice_bridge import make_bridge

_BUILDER = "app.ai_agents.general_agent.factory.builder"
# The shell call a voice turn asks approval for. It is not held for a person (unlike ``git push``), so a saved expiry that
# allows reaches the frame as saved: the approval builder turns it into deny only for a batch holding such a call.
_ASKING_CALL = {
    "reason": "Check that the status page of the server answers.",
    "command": "curl -sS http://127.0.0.1:9/voice-approval",
}


class _ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools: object, **kwargs: object) -> _ScriptedModel:
        return self


@pytest.fixture(autouse=True)
def _checkpointer() -> Iterator[None]:
    set_checkpointer(InMemorySaver())
    yield
    _reset_checkpointer_for_testing()


@pytest.fixture(autouse=True)
async def _empty_execution_cache() -> AsyncIterator[None]:
    await get_execution_cache().close_all()
    yield
    await get_execution_cache().close_all()


@contextmanager
def _user_settings(saved: dict[str, object] | None) -> Iterator[None]:
    """The user's settings as the loader hands them out, ``saved`` being the security config in them.

    The agent profile resolver knows no profile for the voice agent, so the turn runs with the default tool set.
    """
    configs = UserConfigs(
        model_cfg=ModelConfig(model="test/model", api_key="test-key"),
        search_cfg=None,
        search_is_user_configured=False,
        retrieval_dict=None,
        personal_settings_dict={},
        mcp_dict=None,
        security_config_dict=saved,
    )
    resolver = MagicMock()
    resolver.resolve = AsyncMock(return_value=None)
    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", new=AsyncMock(return_value=configs)),
        patch("app.services.agent.profile.profile_resolver.get_agent_profile_resolver", return_value=resolver),
    ):
        yield


async def _voice_params() -> GeneralAgentParams:
    params = await make_bridge()._build_agent_params("Please check the status page of the server.")
    assert params is not None
    return params


@asynccontextmanager
async def _voice_turn(
    saved: dict[str, object] | None, model: _ScriptedModel, tmp_path: Path
) -> AsyncIterator[tuple[GeneralAgent, AsyncGenerator[dict[str, object], None]]]:
    """The first turn of a voice chat as the stream pipeline runs it; the agent is handed back when the caller is done."""
    llms = SimpleNamespace(
        llm=model, fallback_llm=None, safety_fallback_llm=None, stream_fallback_llms=None, privacy_routing_cfg=None, lite_llm=None
    )
    with _user_settings(saved), patch(f"{_BUILDER}.initialize_agent_llms", new=AsyncMock(return_value=llms)):
        # Nothing of the turn may reach the real memory store or event log.
        params = (await _voice_params()).model_copy(
            update={"enable_memory": False, "enable_conversation_search": False, "event_log_dir": str(tmp_path / "event-log")}
        )
        wrapper = AgentFactory.create_general_agent(params)
        context: dict[str, object] = {"execution_mode": ExecutionMode.POOLED, "user_id": "local-user"}
        events = execute_stream_pipeline(wrapper, query=params.query, chat_id=params.chat_id, extra_context=context)
        try:
            yield wrapper, events
        finally:
            await events.aclose()
            await finalize_agent_session(wrapper, chat_id=params.chat_id, agent_id=params.agent_id, extra_context=context)


def _timeout_of(frame: dict[str, object]) -> dict[str, object]:
    """The ``extensions.timeout`` object an approval frame carries to the page."""
    data = cast("dict[str, dict[str, dict[str, object]]]", frame["data"])
    return data["extensions"]["timeout"]


async def _first_approval_timeout(saved: dict[str, object], tmp_path: Path) -> dict[str, object]:
    """The ``extensions.timeout`` of the first approval frame of a voice turn that asks to run a shell command."""
    model = _ScriptedModel(
        responses=[
            AIMessage(content="", tool_calls=[{"name": "bash_code_execute_tool", "args": _ASKING_CALL, "id": "call-1"}]),
            AIMessage(content="finished"),
        ]
    )
    async with _voice_turn(saved, model, tmp_path) as (_, events):
        async for event in events:
            if event.get("type") == "tool_approval_request":
                return _timeout_of(event)
    raise AssertionError("the voice turn never asked for approval")


async def _first_turn_policy(saved: dict[str, object], tmp_path: Path) -> SecurityConfig:
    """The security policy a voice turn runs under; the agent has applied it by the time the stream yields its first event."""
    async with _voice_turn(saved, _ScriptedModel(responses=[AIMessage(content="hello")]), tmp_path) as (wrapper, events):
        await anext(events)
        assert wrapper.agent is not None
        policy = wrapper.agent.config.security_config
    assert policy is not None
    return policy


@pytest.mark.asyncio
async def test_voice_params_carry_the_saved_security_config() -> None:
    saved: dict[str, object] = {"yoloModeEnabled": False, "approvalTimeoutSeconds": 900}

    with _user_settings(saved):
        params = await _voice_params()

    assert params.security_config_raw == saved


@pytest.mark.asyncio
async def test_voice_params_carry_no_security_config_when_nothing_is_saved() -> None:
    with _user_settings(None):
        params = await _voice_params()

    assert params.security_config_raw is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("seconds", "behavior"),
    [(900, "deny"), (45, "allow")],
    ids=["longer_wait_then_deny", "shorter_wait_then_allow"],
)
async def test_first_voice_approval_counts_down_the_saved_seconds(tmp_path: Path, seconds: int, behavior: str) -> None:
    saved: dict[str, object] = {
        "yoloModeEnabled": False,
        "approvalTimeoutSeconds": seconds,
        "approvalTimeoutBehavior": behavior,
    }

    timeout = await _first_approval_timeout(saved, tmp_path)

    assert timeout["seconds"] == seconds
    assert timeout["behavior"] == behavior


@pytest.mark.asyncio
async def test_first_voice_turn_runs_under_the_saved_yolo_choice_and_denylist(tmp_path: Path) -> None:
    saved: dict[str, object] = {
        "yoloModeEnabled": True,
        "approvalTimeoutSeconds": 900,
        "commandDenylist": ["curl -sS http://127.0.0.1:9/blocked"],
    }

    policy = await _first_turn_policy(saved, tmp_path)

    assert policy.yolo_mode_enabled is True
    assert policy.approval_timeout_seconds == 900
    assert policy.command_denylist == ("curl -sS http://127.0.0.1:9/blocked",)
