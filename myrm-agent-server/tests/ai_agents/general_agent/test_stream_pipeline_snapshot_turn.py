"""流式管线在智能体运行之前开始本回合的工作区快照。

[INPUT]
- app.ai_agents.general_agent.stream_pipeline.execute_stream_pipeline（POS: 流式执行管线，在 agent.run 之前调用 begin_turn）
- app.services.checkpoint.snapshot_service.get_snapshot_interceptor（POS: 快照拦截器，此处以录制替身观察入参）

[OUTPUT]
- 有工作区的智能体：begin_turn 先于 agent.run，入参是工作区路径文本、本回合消息 id、智能体 id 与会话 id
- 无工作区的智能体：不调用 begin_turn，也不记警告（没有工作区是常态，不是故障）
- begin_turn 抛错：回合照常运行，记一条警告，由回合的第一个动作补取快照

[POS]
快照随模型的第一次请求并行取，回合里的动作到时就绪或只等剩下的部分；
begin_turn 用的工作区文本与消息 id 必须和工具钩子上报的一致，否则回合去重失效、同一回合取两次快照。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ai_agents.general_agent.agent import GeneralAgent
from app.ai_agents.general_agent.stream_pipeline import execute_stream_pipeline
from app.core.types import ModelConfig
from app.services.agent.execution_cache import ExecutionMode, finalize_agent_session, get_execution_cache


@pytest.fixture(autouse=True)
async def _reset_execution_cache_singleton() -> AsyncGenerator[None, None]:
    await get_execution_cache().close_all()
    yield
    await get_execution_cache().close_all()


@pytest.fixture(autouse=True)
def _mock_security_store_sync() -> Iterator[None]:
    with patch(
        "app.ai_agents.extensions.security_policy_extension.sync_wrapper_security_from_store",
        new=AsyncMock(),
    ):
        yield


async def _run_once(
    *, roots: tuple[str, ...], agent_id: str | None, begin_error: Exception | None = None
) -> list[tuple[str, dict[str, object]]]:
    """Run one turn through the pipeline; returns what the snapshot interceptor and the agent run saw, in order.

    ``begin_error`` makes the interceptor's ``begin_turn`` raise it instead of recording the call.
    """
    from myrm_agent_harness.agent.security.types import SecurityConfig
    from myrm_agent_harness.agent.types import AgentRuntimeConfig

    wrapper = GeneralAgent(
        model_cfg=ModelConfig(model="test-model", api_key="test-key", base_url="http://test"),
        mcp_config=None,
        chat_id="chat-snap",
        agent_id=agent_id,
        declared_allowed_roots=roots,
    )
    steps: list[tuple[str, dict[str, object]]] = []
    skill_agent = MagicMock()
    skill_agent.config = AgentRuntimeConfig(security_config=SecurityConfig(ruleset=()))
    skill_agent.memory_manager = None
    skill_agent.close = AsyncMock()

    async def fake_run(*_args: object, **kwargs: object) -> AsyncGenerator[dict[str, object], None]:
        steps.append(("run", {"message_id": kwargs["message_id"]}))
        yield {"type": "message", "data": "ok"}

    skill_agent.run = fake_run

    async def fake_build(agent_wrapper: GeneralAgent, effective_chat_id: str, user_id: str | None = None) -> MagicMock:
        agent_wrapper.agent = skill_agent
        return skill_agent

    @asynccontextmanager
    async def noop_async_context(*_args: object, **_kwargs: object) -> AsyncGenerator[None, None]:
        yield

    interceptor = MagicMock()
    interceptor.begin_turn.side_effect = begin_error or (lambda **kwargs: steps.append(("begin_turn", kwargs)))

    with (
        patch("app.ai_agents.general_agent.factory.build_general_agent", side_effect=fake_build),
        patch.object(wrapper, "_build_runtime_context", return_value={"session_id": "sess-snap", "query": "hello"}),
        patch("app.platform_utils.get_artifact_processor") as artifact_mock,
        patch("app.services.web_fetch.binding.open_web_fetch_escalation_context", noop_async_context),
        patch("app.services.checkpoint.snapshot_service.get_snapshot_interceptor", return_value=interceptor),
    ):
        artifact_mock.return_value.process_artifacts_ready = MagicMock()
        extra_context: dict[str, object] = {"execution_mode": ExecutionMode.EPHEMERAL}
        async for _ in execute_stream_pipeline(
            wrapper, query="hello", chat_id="chat-snap", message_id="msg-1", extra_context=extra_context
        ):
            pass
        await finalize_agent_session(wrapper, chat_id="chat-snap", agent_id=None, extra_context=extra_context)
    return steps


@pytest.mark.asyncio
async def test_the_turn_snapshot_begins_before_the_agent_runs(tmp_path: Path) -> None:
    root = tmp_path / "workspace"

    steps = await _run_once(roots=(str(root),), agent_id="agent-9")

    assert steps == [
        (
            "begin_turn",
            {"chat_id": "chat-snap", "workspace_path": str(root), "turn_id": "msg-1", "agent_id": "agent-9"},
        ),
        ("run", {"message_id": "msg-1"}),
    ]


@pytest.mark.asyncio
async def test_the_workspace_is_reported_as_the_executor_reports_it(tmp_path: Path) -> None:
    """The executor keeps ``str(Path(root))``; a root written with a trailing slash must key the same turn."""
    root = tmp_path / "workspace"

    steps = await _run_once(roots=(f"{root}/",), agent_id=None)

    begin = steps[0][1]
    assert begin["workspace_path"] == str(root)
    assert begin["agent_id"] == "default"


def _start_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING and "turn snapshot" in r.getMessage()]


@pytest.mark.asyncio
async def test_an_agent_without_a_workspace_has_nothing_to_snapshot(caplog: pytest.LogCaptureFixture) -> None:
    """Having no workspace is the normal case for many agents: no call and no warning, every turn."""
    with caplog.at_level(logging.WARNING):
        steps = await _run_once(roots=(), agent_id="agent-9")

    assert [name for name, _ in steps] == ["run"]
    assert _start_warnings(caplog) == []


@pytest.mark.asyncio
async def test_a_snapshot_that_cannot_start_does_not_stop_the_turn(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        steps = await _run_once(roots=(str(tmp_path / "workspace"),), agent_id=None, begin_error=OSError("disk gone"))

    assert steps == [("run", {"message_id": "msg-1"})]
    assert [m for m in _start_warnings(caplog) if "chat-snap" in m and "disk gone" in m]
