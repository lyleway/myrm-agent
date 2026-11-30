"""Voice bridge: the saved security config reaches the first approval of a voice chat.

A voice turn is assembled by ``VoiceAgentBridge._build_agent_params`` and run by the production factory, builder and stream
pipeline, so the approval frame is the one the page would be handed. Only the model (scripted) and the settings store (a
stand-in loader) are replaced.

An agent applies the policy its build was given once more when it first runs, after the per-turn reload. A voice turn whose
params carry no saved config therefore counted down the default seconds on the first turn of every chat.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.ai_agents.agent_params import GeneralAgentParams
from app.ai_agents.agents import AgentFactory
from app.ai_agents.general_agent.stream_pipeline import execute_stream_pipeline
from app.core.channel_bridge.config_loader import UserConfigs
from app.core.types import ModelConfig
from app.platform_utils import _reset_checkpointer_for_testing, set_checkpointer
from app.services.agent.execution_cache import ExecutionMode, finalize_agent_session, get_execution_cache
from tests.support.voice_bridge import make_bridge

_BUILDER = "app.ai_agents.general_agent.factory.builder"
# A command that asks for approval without being held for a person (unlike ``git push``), so a saved expiry that allows
# reaches the frame as saved: the approval builder turns it into deny only for a batch holding such a call.
_ASKING_COMMAND = {"command": "curl -sS http://127.0.0.1:9/voice-approval"}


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


def _timeout_of(frame: dict[str, object]) -> dict[str, object]:
    """The ``extensions.timeout`` object an approval frame carries to the page."""
    data = cast("dict[str, dict[str, dict[str, object]]]", frame["data"])
    return data["extensions"]["timeout"]


async def _first_approval_timeout(saved: dict[str, object], tmp_path: Path) -> dict[str, object]:
    """The ``extensions.timeout`` of the first approval frame of a voice turn that asks to run a shell command."""
    model = _ScriptedModel(
        responses=[
            AIMessage(content="", tool_calls=[{"name": "bash_code_execute_tool", "args": _ASKING_COMMAND, "id": "call-1"}]),
            AIMessage(content="finished"),
        ]
    )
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
        timeout: dict[str, object] | None = None
        async for event in execute_stream_pipeline(wrapper, query=params.query, chat_id=params.chat_id, extra_context=context):
            if event.get("type") == "tool_approval_request":
                timeout = _timeout_of(event)
                break
        await finalize_agent_session(wrapper, chat_id=params.chat_id, agent_id=params.agent_id, extra_context=context)

    assert timeout is not None, "the voice turn never asked for approval"
    return timeout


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
