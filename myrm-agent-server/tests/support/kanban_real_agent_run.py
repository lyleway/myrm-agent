"""The kanban run entry with its inputs fixed, and the real agent run with only what it reads replaced.

[INPUT]
- app.services.kanban.task_runner::KanbanTaskRunner (POS: the production run entry these helpers wrap)

[OUTPUT]
- run_surfaces: the run entry with its inputs fixed; ``execute_agent`` stands in for the whole agent run when given
- real_agent_run: the real agent run, so the accumulator the runner reads is the one the run's events were fed to; only
  what it reads (configuration, model, the agent and its event stream) is replaced

[POS]
Shared by the kanban run tests that pin what a run does with the events of its agent stream.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import ExitStack, contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.types import ModelConfig
from app.services.kanban.task_runner import KanbanTaskRunner

_RUNNER = "app.services.kanban.task_runner.runner"


@contextmanager
def run_surfaces(runner: KanbanTaskRunner, execute_agent: AsyncMock | None = None) -> Iterator[None]:
    """The run entry with its inputs fixed; ``execute_agent`` stands in for the whole agent run when given."""
    with ExitStack() as stack:
        stack.enter_context(patch(f"{_RUNNER}.build_task_context", new=AsyncMock(return_value="context")))
        stack.enter_context(patch(f"{_RUNNER}.resolve_agent_profile", new=AsyncMock(return_value=None)))
        stack.enter_context(patch(f"{_RUNNER}.resolve_workspace", new=AsyncMock(return_value=None)))
        stack.enter_context(patch(f"{_RUNNER}.build_multimodal_query", new=AsyncMock(return_value="query")))
        if execute_agent is not None:
            stack.enter_context(patch.object(runner, "_execute_agent", execute_agent))
        yield


@contextmanager
def real_agent_run(runner: KanbanTaskRunner, stream: Callable[..., AsyncIterator[dict[str, object]]]) -> Iterator[None]:
    """The real agent run: only what it reads (configuration, model, the agent and its event stream) is replaced."""
    model_cfg = ModelConfig(model="test-model", api_key="test-key")
    configs = MagicMock()
    configs.retrieval_dict = {}
    configs.providers_dict = {"providers": []}
    configs.security_config_dict = {}
    configs.search_cfg = {"searchService": "tavily"}
    configs.search_is_user_configured = False
    settings = MagicMock()
    settings.database.event_log_dir = "/tmp/kanban-real-agent-run-test"
    settings.event_log_max_jsonl_line_bytes = 1024
    with ExitStack() as stack:
        stack.enter_context(run_surfaces(runner))
        stack.enter_context(patch("app.ai_agents.agents.AgentFactory.create_general_agent", return_value=AsyncMock()))
        stack.enter_context(patch("app.core.channel_bridge.config_loader.load_user_configs", new=AsyncMock(return_value=configs)))
        stack.enter_context(patch("app.core.channel_bridge.model_resolver.resolve_model_config", return_value=model_cfg))
        stack.enter_context(patch("app.core.channel_bridge.model_resolver.enrich_model_capabilities", return_value=model_cfg))
        stack.enter_context(patch("app.core.channel_bridge.model_resolver.enrich_model_context_window", return_value=model_cfg))
        stack.enter_context(patch("app.services.agent.swarm_fission_resume.stream_with_swarm_fission_resume", new=stream))
        stack.enter_context(patch("app.config.settings.get_settings", return_value=settings))
        yield
