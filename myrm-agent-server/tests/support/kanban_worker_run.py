"""One kanban task through the production worker assembly, with a scripted model as its LLM.

[INPUT]
- app.services.kanban.task_runner.agent_run::execute_agent (POS: the worker agent assembly and stream drain of one task)
- app.ai_agents.agents::AgentFactory (POS: the production agent factory; only its event log directory is redirected)
- app.core.channel_bridge.config_loader::UserConfigs (POS: the saved user configuration a worker is built from)

[OUTPUT]
- ScriptedModel: a chat model that answers from a list, ignores tool binding and keeps every message list it was called with
- WorkerRun: the parameters the worker was built with and what its stream ended on
- run_worker: drives one task and returns a ``WorkerRun``

[POS]
Shared by the tests that run a worker for real: the factory, the builder and the stream pipeline are the production ones;
the model (scripted) and the settings store (a stand-in loader) are replaced. The checkpointer is the one the calling test
installed, so two runs of the same task in one test share it and the second continues the thread of the first, as in
production.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask
from pydantic import Field

from app.ai_agents.agent_params import GeneralAgentParams
from app.ai_agents.agents import AgentFactory
from app.ai_agents.general_agent.agent import GeneralAgent
from app.core.channel_bridge.config_loader import UserConfigs
from app.core.types import ModelConfig
from app.services.kanban.task_runner.agent_run import execute_agent
from app.services.kanban.task_runner.stream import _StreamAccumulator

_BUILDER = "app.ai_agents.general_agent.factory.builder"
_MODEL = ModelConfig(model="test/model", api_key="test-key")


class ScriptedModel(FakeMessagesListChatModel):
    """Answers from ``responses`` in order and keeps the messages of every call, so a test reads what the model was shown."""

    calls: list[list[BaseMessage]] = Field(default_factory=list)

    def bind_tools(self, tools: object, **kwargs: object) -> ScriptedModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        self.calls.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


@dataclass(frozen=True)
class WorkerRun:
    params: GeneralAgentParams
    acc: _StreamAccumulator


async def run_worker(
    task: KanbanTask,
    model: ScriptedModel,
    tmp_path: Path,
    *,
    saved_security: dict[str, object],
    query: str = "Do it.",
) -> WorkerRun:
    """Run ``task`` through the production worker assembly with ``model`` as its LLM and ``saved_security`` as the user's saved policy."""
    store = InMemoryKanbanStore()
    await store.save_board(KanbanBoard(board_id=task.board_id, name="Board"))
    await store.save_task(task)
    configs = UserConfigs(
        model_cfg=_MODEL,
        search_cfg=None,
        search_is_user_configured=False,
        retrieval_dict=None,
        personal_settings_dict=None,
        mcp_dict=None,
        security_config_dict=saved_security,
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
        await execute_agent(store, task, query, None, acc=acc)
    return WorkerRun(params=built[0], acc=acc)
