"""The security policy a kanban worker runs under: approval-free by default, the saved policy for a task that asks for it.

[INPUT]
- app.services.kanban.task_runner.agent_run::execute_agent (POS: the worker agent assembly and stream drain of one task)
- app.core.channel_bridge.persistent_background::INHERIT_APPROVAL_POLICY_KEY (POS: the metadata mark of a task that asks to be judged under the saved policy)
- app.services.kanban.task_runner.stream::_StreamAccumulator (POS: what the run's stream ended on)

[OUTPUT]
Pins that a worker is built approval-free unless its task asks to be judged under the saved policy, and that a task which
asks is built with the saved security config as it is, also when the user saved none. The run is the production factory,
builder and stream pipeline: only the model (scripted) and the settings store (a stand-in loader) are replaced, so the approval
the saved policy asks for is the one the run stops on, and a task that does not ask runs the same call to its end.

An agent applies the policy its build was given once more when it first runs, after the per-turn reload: the config a worker is
built with decides the first turn of its task.

[POS]
tests/services/kanban/test_task_runner_saved_policy.py
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask

from app.ai_agents.agent_params import GeneralAgentParams
from app.ai_agents.agents import AgentFactory
from app.ai_agents.general_agent.agent import GeneralAgent
from app.core.channel_bridge.config_loader import UserConfigs
from app.core.channel_bridge.persistent_background import INHERIT_APPROVAL_POLICY_KEY
from app.core.types import ModelConfig
from app.platform_utils import _reset_checkpointer_for_testing, set_checkpointer
from app.services.kanban.task_runner.agent_run import _worker_security_config, execute_agent
from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON
from app.services.kanban.task_runner.stream import _StreamAccumulator

_BUILDER = "app.ai_agents.general_agent.factory.builder"
_MODEL = ModelConfig(model="test/model", api_key="test-key")
# A shell call the default policy asks approval for; it goes to a port nothing listens on.
_ASKING_CALL = {
    "reason": "Check that the status page of the server answers.",
    "command": "curl -sS http://127.0.0.1:9/handed-over",
}
_SAVED_TO_ASK: dict[str, object] = {"yoloModeEnabled": False}


class _ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools: object, **kwargs: object) -> _ScriptedModel:
        return self


@pytest.fixture
def _production_pipeline() -> Iterator[None]:
    set_checkpointer(InMemorySaver())
    yield
    _reset_checkpointer_for_testing()


@dataclass(frozen=True)
class _WorkerRun:
    params: GeneralAgentParams
    acc: _StreamAccumulator


def _task(*, inherits: bool) -> KanbanTask:
    metadata: dict[str, object] = {INHERIT_APPROVAL_POLICY_KEY: True} if inherits else {}
    return KanbanTask(task_id="t1", board_id="board-1", title="Look into it.", metadata=metadata)


async def _run_worker(task: KanbanTask, model: _ScriptedModel, tmp_path: Path) -> _WorkerRun:
    """Run ``task`` through the production worker assembly with ``model`` as its LLM, the user's saved config asking approval."""
    store = InMemoryKanbanStore()
    await store.save_board(KanbanBoard(board_id="board-1", name="Board"))
    await store.save_task(task)
    configs = UserConfigs(
        model_cfg=_MODEL,
        search_cfg=None,
        search_is_user_configured=False,
        retrieval_dict=None,
        personal_settings_dict=None,
        mcp_dict=None,
        security_config_dict=_SAVED_TO_ASK,
    )
    llms = SimpleNamespace(
        llm=model, fallback_llm=None, safety_fallback_llm=None, stream_fallback_llms=None, privacy_routing_cfg=None, lite_llm=None
    )
    built: list[GeneralAgentParams] = []
    create_agent = AgentFactory.create_general_agent

    def create_isolated(params: GeneralAgentParams) -> GeneralAgent:
        # Nothing of the run may reach the real event log.
        built.append(params)
        return create_agent(params.model_copy(update={"event_log_dir": str(tmp_path / "event-log")}))

    acc = _StreamAccumulator()
    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", new=AsyncMock(return_value=configs)),
        patch("app.core.channel_bridge.model_resolver.resolve_model_config", return_value=_MODEL),
        patch(f"{_BUILDER}.initialize_agent_llms", new=AsyncMock(return_value=llms)),
        patch.object(AgentFactory, "create_general_agent", side_effect=create_isolated),
    ):
        await execute_agent(store, task, "Do it.", None, acc=acc)
    return _WorkerRun(params=built[0], acc=acc)


def _asks_for_a_shell_call() -> _ScriptedModel:
    return _ScriptedModel(
        responses=[
            AIMessage(content="", tool_calls=[{"name": "bash_code_execute_tool", "args": _ASKING_CALL, "id": "call-1"}]),
            AIMessage(content="finished"),
        ]
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("_production_pipeline")
async def test_a_task_that_asks_for_the_saved_policy_stops_on_the_approval_that_policy_asks_for(tmp_path: Path) -> None:
    run = await _run_worker(_task(inherits=True), _asks_for_a_shell_call(), tmp_path)

    assert run.acc.unanswered_request_reason == APPROVAL_NEEDED_BLOCK_REASON
    assert run.params.security_config_raw == _SAVED_TO_ASK
    # The answer comes after the shell call returns to the model: the run stopped before the call ran.
    assert not run.acc.answer.text.strip()


@pytest.mark.asyncio
@pytest.mark.usefixtures("_production_pipeline")
async def test_a_task_that_does_not_ask_is_built_approval_free(tmp_path: Path) -> None:
    model = _ScriptedModel(responses=[AIMessage(content="finished")])

    run = await _run_worker(_task(inherits=False), model, tmp_path)

    assert run.params.security_config_raw is not None
    assert run.params.security_config_raw["yolo_mode_enabled"] is True
    assert run.params.security_config_raw["yolo_mode_timeout"] is None
    assert _SAVED_TO_ASK == {"yoloModeEnabled": False}
    assert run.acc.unanswered_request_reason is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("_production_pipeline")
async def test_a_task_that_does_not_ask_runs_the_call_the_saved_policy_asks_approval_for(tmp_path: Path) -> None:
    run = await _run_worker(_task(inherits=False), _asks_for_a_shell_call(), tmp_path)

    assert run.acc.unanswered_request_reason is None
    # The model's second reply comes after the shell call returned to it: the run did not stop for approval.
    assert run.acc.answer.text.strip() == "finished"


_TIMED_YOLO: dict[str, object] = {"yolo_mode_enabled": True, "yolo_mode_enabled_at": 1.0, "yolo_mode_timeout": 60}


@pytest.mark.parametrize("saved", [None, _SAVED_TO_ASK, _TIMED_YOLO], ids=["none-saved", "ask-saved", "timed-yolo-saved"])
def test_a_task_that_asks_is_built_with_the_saved_config_whatever_it_is(saved: dict[str, object] | None) -> None:
    assert _worker_security_config(saved, inherit_approval_policy=True) == (saved or {})


def test_a_user_with_no_saved_config_gets_an_approval_free_worker_for_a_task_that_does_not_ask() -> None:
    config = _worker_security_config(None, inherit_approval_policy=False)

    assert config["yolo_mode_enabled"] is True
    assert config["yolo_mode_timeout"] is None


def test_a_timed_yolo_the_user_saved_is_left_as_saved_for_a_task_that_does_not_ask() -> None:
    assert _worker_security_config(_TIMED_YOLO, inherit_approval_policy=False) == _TIMED_YOLO
