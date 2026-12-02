"""What the stream pipeline sets up around a turn while the agent is not yet, or no longer, the one deciding.

The agent only sees what the pipeline hands it: the query, the run context and the cancel token. The pipeline adds the
roster of subagents the agent may delegate to, tells the client what a prewarm was still doing and when a model overlay
was left out, gives a goal's turn what earlier goals taught, and stops forwarding once the turn is cancelled.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Iterator
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.agent.types import AgentRuntimeConfig
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

from app.ai_agents.general_agent.agent import GeneralAgent
from app.ai_agents.general_agent.stream_pipeline import execute_stream_pipeline
from app.core.types import ModelConfig
from app.services.agent.execution_cache import ExecutionMode, finalize_agent_session, get_execution_cache
from app.services.agent.execution_cache.prewarm.coordinator import _reset_turn_prewarm_coordinator_for_testing
from app.services.agent.execution_cache.registry import _reset_execution_cache_for_testing
from app.services.agent.stream_session.moa_overlay_setup import (
    MOA_OVERLAY_SKIP_NO_REFERENCE_CONFIGS,
    MOA_OVERLAY_SKIP_NO_REFERENCE_LLMS,
)
from tests.support.pooled_pipeline import skill_agent_mock, stubbed_pipeline_edges

_CHAT = "chat-turn-setup"
_MESSAGE = "msg-turn-setup"
_TEAM: dict[str, object] = {
    "researcher": {"display_name": "Researcher", "description": "Finds sources"},
    "writer": {"system_prompt": "x" * 100},
    "not-a-config": "ignored",
}


@pytest.fixture(autouse=True)
async def _fresh_execution_cache() -> AsyncGenerator[None, None]:
    _reset_execution_cache_for_testing()
    _reset_turn_prewarm_coordinator_for_testing()
    yield
    await get_execution_cache().close_all()
    _reset_execution_cache_for_testing()
    _reset_turn_prewarm_coordinator_for_testing()


@pytest.fixture(autouse=True)
def _mock_security_store_sync() -> Iterator[None]:
    with patch("app.ai_agents.extensions.security_policy_extension.sync_wrapper_security_from_store", new=AsyncMock()):
        yield


@dataclass
class _Run:
    """What one turn handed the agent."""

    query: object = None
    context: dict[str, object] = field(default_factory=dict)


def _wrapper(*, jit_subagents: dict[str, object] | None = None) -> GeneralAgent:
    return GeneralAgent(
        model_cfg=ModelConfig(model="test-model", api_key="test-key", base_url="http://test"),
        mcp_config=None,
        chat_id=_CHAT,
        jit_subagents=jit_subagents,
    )


def _skill_agent(run: _Run, *events: dict[str, object], after_first: Callable[[], None] | None = None) -> MagicMock:
    """An agent that records its query and context, answers with ``events``, and runs ``after_first`` once the first is read."""
    skill_agent = skill_agent_mock()

    async def agent_run(query: object, **kwargs: object) -> AsyncGenerator[dict[str, object], None]:
        context = kwargs["context"]
        assert isinstance(context, dict)
        run.query, run.context = query, context
        for index, event in enumerate(events or ({"type": "message", "data": "ok"},)):
            yield event
            if index == 0 and after_first is not None:
                after_first()

    skill_agent.run = agent_run
    return skill_agent


async def _turn(
    wrapper: GeneralAgent,
    skill_agent: MagicMock,
    *,
    query: object = "hello",
    mode: ExecutionMode = ExecutionMode.EPHEMERAL,
    extra_context: dict[str, object] | None = None,
    cancel_token: CancellationToken | None = None,
) -> list[dict[str, object]]:
    async def build(agent_wrapper: GeneralAgent, effective_chat_id: str, user_id: str | None = None) -> MagicMock:
        agent_wrapper.agent = skill_agent
        return skill_agent

    context: dict[str, object] = {"execution_mode": mode, **(extra_context or {})}
    events: list[dict[str, object]] = []
    with (
        patch("app.ai_agents.general_agent.factory.build_general_agent", side_effect=build),
        stubbed_pipeline_edges(session_id="sess-setup"),
    ):
        async for event in execute_stream_pipeline(
            wrapper, query=query, chat_id=_CHAT, message_id=_MESSAGE, cancel_token=cancel_token, extra_context=context
        ):
            events.append(event)
        await finalize_agent_session(wrapper, chat_id=_CHAT, agent_id=None, extra_context=context)
    return events


@pytest.mark.asyncio
async def test_the_team_the_agent_may_delegate_to_is_appended_to_a_text_query() -> None:
    run = _Run()

    await _turn(_wrapper(jit_subagents=_TEAM), _skill_agent(run))

    assert isinstance(run.query, str)
    assert run.query.startswith("hello\n")
    assert "<Available_Team_Roster>" in run.query
    assert "`delegate_task` tool" in run.query
    assert "  - 'researcher': [Researcher] Finds sources" in run.query
    assert f"  - 'writer': [writer] {'x' * 80}\n" in run.query, (
        "a description-less subagent is told by its prompt, cut to 80 characters"
    )
    assert "not-a-config" not in run.query, "an entry that is no config is not listed"
    assert run.query.endswith("</Available_Team_Roster>")


@pytest.mark.asyncio
async def test_the_team_is_appended_as_a_text_part_of_a_multimodal_query_without_touching_the_original() -> None:
    run = _Run()
    sent: list[dict[str, object]] = [
        {"type": "text", "text": "look"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
    ]

    await _turn(_wrapper(jit_subagents=_TEAM), _skill_agent(run), query=sent)

    assert isinstance(run.query, list)
    assert run.query[:2] == sent
    assert run.query[2]["type"] == "text"
    assert "<Available_Team_Roster>" in run.query[2]["text"]
    assert len(sent) == 2, "the caller's list is left as it was sent"


@pytest.mark.asyncio
@pytest.mark.parametrize("team", [None, {}], ids=["no-team", "empty-team"])
async def test_without_a_team_the_query_reaches_the_agent_as_sent(team: dict[str, object] | None) -> None:
    run = _Run()

    await _turn(_wrapper(jit_subagents=team), _skill_agent(run))

    assert run.query == "hello"


@pytest.mark.asyncio
async def test_a_cancelled_turn_forwards_nothing_after_the_event_that_was_read_when_it_was_cancelled() -> None:
    token = CancellationToken()
    run = _Run()
    agent = _skill_agent(
        run,
        {"type": "message", "data": "first"},
        {"type": "message", "data": "second"},
        after_first=token.cancel,
    )

    events = await _turn(_wrapper(), agent, cancel_token=token)

    assert [event["data"] for event in events] == ["first"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("references", "ran_out_of_models", "reported"),
    [
        ([], None, MOA_OVERLAY_SKIP_NO_REFERENCE_CONFIGS),
        ([object()], MOA_OVERLAY_SKIP_NO_REFERENCE_LLMS, MOA_OVERLAY_SKIP_NO_REFERENCE_LLMS),
        ([object()], None, None),
    ],
    ids=["no-reference-configs", "no-reference-models-could-be-built", "overlay-runs"],
)
async def test_a_model_overlay_that_cannot_run_is_reported_with_the_reason(
    references: list[object], ran_out_of_models: str | None, reported: str | None
) -> None:
    wrapper = _wrapper()
    wrapper.moa_overlay_skip_reason = ran_out_of_models

    with patch(
        "app.services.agent.stream_session.moa_overlay_setup.resolve_moa_overlay_models",
        new=AsyncMock(return_value=({"enabled": True}, references)),
    ):
        events = await _turn(wrapper, _skill_agent(_Run()))

    skipped = [event for event in events if event.get("step_key") == "moa_overlay_skipped"]
    if reported is None:
        assert skipped == []
    else:
        assert skipped == [
            {
                "type": "status",
                "messageId": _MESSAGE,
                "step_key": "moa_overlay_skipped",
                "status": "warning",
                "data": {"reason": reported},
            }
        ]


@pytest.mark.asyncio
async def test_a_turn_without_an_overlay_reports_no_skipped_overlay() -> None:
    with patch(
        "app.services.agent.stream_session.moa_overlay_setup.resolve_moa_overlay_models",
        new=AsyncMock(return_value=(None, None)),
    ):
        events = await _turn(_wrapper(), _skill_agent(_Run()))

    assert [event for event in events if event.get("step_key") == "moa_overlay_skipped"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prewarm_context", "cleared"),
    [
        ({"turn_prewarm_still_warming": True}, ["turn_prewarm_agent_clear"]),
        ({"memory_brief_status": {"reason": "brief_pending"}}, ["turn_prewarm_memory_clear"]),
        (
            {"turn_prewarm_still_warming": True, "memory_brief_status": {"reason": "brief_pending"}},
            ["turn_prewarm_agent_clear", "turn_prewarm_memory_clear"],
        ),
        ({"memory_brief_status": {"reason": "memory_disabled"}}, []),
        ({}, []),
    ],
    ids=["agent-was-warming", "brief-was-pending", "both", "brief-not-needed", "nothing-was-pending"],
)
async def test_a_turn_clears_the_waiting_notices_of_the_prewarm_work_it_ended_up_taking(
    prewarm_context: dict[str, object], cleared: list[str]
) -> None:
    events = await _turn(_wrapper(), _skill_agent(_Run()), mode=ExecutionMode.POOLED, extra_context=prewarm_context)

    clears = [event for event in events if str(event.get("step_key", "")).startswith("turn_prewarm_")]
    assert [event["step_key"] for event in clears] == cleared
    assert all(event["status"] == "success" and event["messageId"] == _MESSAGE for event in clears)
    assert events[-1] == {"type": "message", "data": "ok"}, "the notices come before the agent's own events"


@pytest.mark.asyncio
async def test_a_turn_whose_security_config_cannot_be_settled_stops_before_the_agent_runs() -> None:
    run = _Run()
    skill_agent = _skill_agent(run)
    skill_agent.config = AgentRuntimeConfig(security_config=None)

    with (
        patch("app.ai_agents.extensions.security_policy_extension.refresh_wrapper_security_config"),
        pytest.raises(RuntimeError, match="security_config is None after refresh"),
    ):
        await _turn(_wrapper(), skill_agent)

    assert run.query is None, "the agent never ran"


def _goal_provider(*, learnings_already: bool) -> MagicMock:
    goal = MagicMock(objective="ship the weekly report")
    goal.metadata = {"relevant_learnings": ["known"]} if learnings_already else {}
    provider = MagicMock()
    provider.get_active_goal = AsyncMock(return_value=goal)
    return provider


@pytest.mark.asyncio
async def test_a_goal_turn_carries_what_earlier_goals_taught_and_the_hooks_that_settle_the_goal() -> None:
    run = _Run()
    skill_agent = _skill_agent(run)
    skill_agent.memory_manager = MagicMock()
    provider = _goal_provider(learnings_already=False)
    goal = provider.get_active_goal.return_value

    with patch(
        "app.ai_agents.general_agent.goal_learnings.retrieve_relevant_learnings",
        new=AsyncMock(return_value=["prefer the weekly template"]),
    ) as retrieve:
        await _turn(_wrapper(), skill_agent, extra_context={"goal_provider": provider})

    retrieve.assert_awaited_once_with(skill_agent.memory_manager, "ship the weekly report")
    assert goal.metadata["relevant_learnings"] == ["prefer the weekly template"]
    assert {"on_goal_terminal", "on_loop_restart", "on_goal_hold"} <= set(run.context)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("has_memory", "learnings_already", "found"),
    [(True, True, ["new"]), (False, False, ["new"]), (True, False, [])],
    ids=["goal-already-has-learnings", "agent-has-no-memory", "nothing-relevant-found"],
)
async def test_a_goal_gets_no_learnings_it_has_or_cannot_look_up_or_that_do_not_exist(
    has_memory: bool, learnings_already: bool, found: list[str]
) -> None:
    skill_agent = _skill_agent(_Run())
    skill_agent.memory_manager = MagicMock() if has_memory else None
    provider = _goal_provider(learnings_already=learnings_already)
    goal = provider.get_active_goal.return_value
    before = dict(goal.metadata)

    with patch(
        "app.ai_agents.general_agent.goal_learnings.retrieve_relevant_learnings",
        new=AsyncMock(return_value=found),
    ):
        await _turn(_wrapper(), skill_agent, extra_context={"goal_provider": provider})

    assert goal.metadata == before
