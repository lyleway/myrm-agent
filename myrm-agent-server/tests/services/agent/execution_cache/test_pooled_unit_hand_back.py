"""A pooled turn hands its unit back to the cache while it still holds the scope's turn guard.

The scope's next turn, above all the resume of an interrupt's answer, starts the moment the guard opens. A unit handed
back after that is replaced under the resume: it finds no parked mark and builds a unit of its own, and the call that
waited on the answer loses the browser tab it acts on. These tests end turns in every way a request can, and read at
each hand-back whether the guard was still held.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langgraph.types import Command

from app.ai_agents.general_agent.agent import GeneralAgent
from app.ai_agents.general_agent.stream_pipeline import execute_stream_pipeline
from app.core.types import ModelConfig
from app.services.agent.execution_cache import (
    BuiltExecutionUnit,
    ExecutionMode,
    build_execution_scope_key,
    compute_execution_fingerprint,
    finalize_agent_session,
    get_execution_cache,
)
from app.services.agent.execution_cache.prewarm.coordinator import _reset_turn_prewarm_coordinator_for_testing
from app.services.agent.execution_cache.registry import ChatAgentExecutionCache, _reset_execution_cache_for_testing
from tests.support.pooled_pipeline import skill_agent_mock, stubbed_pipeline_edges

_CHAT = "chat-hand-back"
_AGENT = "agent-hand-back"
_POOLED: dict[str, object] = {"execution_mode": ExecutionMode.POOLED}
_INTERRUPT: dict[str, object] = {"type": "tool_approval_request", "data": {"tool_name": "browser_click"}}
_MESSAGE: dict[str, object] = {"type": "message", "data": "ok"}
_STALL = "stall"
_ScriptItem = dict[str, object] | Exception | str


@pytest.fixture(autouse=True)
async def _fresh_execution_cache() -> AsyncGenerator[None, None]:
    _reset_execution_cache_for_testing()
    _reset_turn_prewarm_coordinator_for_testing()
    yield
    await get_execution_cache().close_all()
    _reset_execution_cache_for_testing()
    _reset_turn_prewarm_coordinator_for_testing()


@dataclass
class _Chat:
    """What the stand-in factory and agents recorded while one test's turns ran."""

    runs: list[list[_ScriptItem]]
    built: list[MagicMock] = field(default_factory=list)
    ran_on: list[MagicMock] = field(default_factory=list)


@contextmanager
def _pooled_chat(*runs: list[_ScriptItem]) -> Iterator[_Chat]:
    """Pooled turns on stand-in agents: the n-th run of any agent emits the n-th script of ``runs``.

    A script item is an event to emit, an exception to raise, or ``_STALL`` to wait there until the turn is cancelled.
    """
    chat = _Chat(runs=list(runs))

    async def build_general_agent(agent_wrapper: GeneralAgent, effective_chat_id: str, user_id: str | None = None) -> MagicMock:
        skill_agent = skill_agent_mock()

        async def run(*_args: object, **_kwargs: object) -> AsyncGenerator[dict[str, object], None]:
            chat.ran_on.append(skill_agent)
            for item in chat.runs.pop(0):
                if isinstance(item, Exception):
                    raise item
                if isinstance(item, str):
                    await asyncio.Event().wait()
                else:
                    yield item

        skill_agent.run = run
        chat.built.append(skill_agent)
        agent_wrapper.agent = skill_agent
        return skill_agent

    with (
        patch("app.ai_agents.general_agent.factory.build_general_agent", side_effect=build_general_agent),
        patch("app.ai_agents.extensions.security_policy_extension.sync_wrapper_security_from_store", new=AsyncMock()),
        stubbed_pipeline_edges(session_id="sess-hand-back"),
    ):
        yield chat


@contextmanager
def _recorded_hand_backs() -> Iterator[list[tuple[str, bool]]]:
    """Each write-back and turn-end mark the cache receives, with whether the scope's turn guard was held for it."""
    hand_backs: list[tuple[str, bool]] = []
    refresh_unit, release = ChatAgentExecutionCache.refresh_unit, ChatAgentExecutionCache.release

    async def recording_refresh_unit(self: ChatAgentExecutionCache, scope_key: str, unit: BuiltExecutionUnit) -> None:
        hand_backs.append(("refresh_unit", await self.is_scope_turn_active(scope_key)))
        await refresh_unit(self, scope_key, unit)

    async def recording_release(self: ChatAgentExecutionCache, scope_key: str, *, parked: bool = False) -> None:
        hand_backs.append((f"release(parked={parked})", await self.is_scope_turn_active(scope_key)))
        await release(self, scope_key, parked=parked)

    with (
        patch.object(ChatAgentExecutionCache, "refresh_unit", recording_refresh_unit),
        patch.object(ChatAgentExecutionCache, "release", recording_release),
    ):
        yield hand_backs


def _wrapper(model: str) -> GeneralAgent:
    """A request's wrapper; the model is part of the unit's fingerprint, so another model asks for another unit."""
    return GeneralAgent(
        model_cfg=ModelConfig(model=model, api_key="test-key", base_url="http://test"),
        mcp_config=None,
        chat_id=_CHAT,
        agent_id=_AGENT,
    )


def _stream(wrapper: GeneralAgent, query: str | Command[object]) -> AsyncGenerator[dict[str, object], None]:
    return execute_stream_pipeline(wrapper, query=query, chat_id=_CHAT, extra_context=_POOLED)


async def _finalize(wrapper: GeneralAgent) -> None:
    await finalize_agent_session(wrapper, chat_id=_CHAT, agent_id=_AGENT, extra_context=_POOLED)


async def _end_turn(
    wrapper: GeneralAgent,
    stream: AsyncGenerator[dict[str, object], None],
    trailing_work: asyncio.Event | None = None,
) -> None:
    """What a request does with its stream: read it to the end, finish its trailing work, finalize.

    The gateway's closing work (a desktop session's close, the idle status) sits between the stream's end and the finalize.
    """
    try:
        async for _ in stream:
            pass
        if trailing_work is not None:
            await trailing_work.wait()
    finally:
        await _finalize(wrapper)


async def _run_turn(wrapper: GeneralAgent, query: str | Command[object] = "hello") -> None:
    await _end_turn(wrapper, _stream(wrapper, query))


async def _let_tasks_run() -> None:
    """Yield to the loop until every other task waits at the await it blocks on."""
    for _ in range(300):
        await asyncio.sleep(0)


async def _park_a_turn_still_in_its_trailing_work() -> tuple[asyncio.Task[None], asyncio.Event]:
    """Run a turn to its interrupt and end its stream, with its request held before the finalize."""
    parking = _wrapper("model-a")
    trailing_work = asyncio.Event()
    ending = asyncio.create_task(_end_turn(parking, _stream(parking, "open the page"), trailing_work))
    await _let_tasks_run()
    return ending, trailing_work


@pytest.mark.asyncio
async def test_a_resume_that_arrives_during_the_requests_trailing_work_continues_on_the_unit_its_turn_parked_in() -> None:
    """A page that auto-approves answers the card within a moment, before the request that raised it is done."""
    assert compute_execution_fingerprint(_wrapper("model-a")) != compute_execution_fingerprint(_wrapper("model-b"))
    with _pooled_chat([_INTERRUPT], [_MESSAGE]) as chat:
        ending, trailing_work = await _park_a_turn_still_in_its_trailing_work()

        await _run_turn(_wrapper("model-b"), Command(resume={"approved": True}))
        trailing_work.set()
        await ending

    assert len(chat.built) == 1
    assert chat.ran_on == [chat.built[0], chat.built[0]]


@pytest.mark.asyncio
async def test_a_prewarm_that_arrives_during_the_requests_trailing_work_leaves_the_unit_its_turn_parked_in() -> None:
    scope_key = build_execution_scope_key(_CHAT, _AGENT)
    assert scope_key is not None
    prewarm_builds: list[str] = []

    async def build_prewarmed_unit() -> BuiltExecutionUnit:
        prewarm_builds.append(scope_key)
        return BuiltExecutionUnit(skill_agent=skill_agent_mock())

    with _pooled_chat([_INTERRUPT]) as chat:
        ending, trailing_work = await _park_a_turn_still_in_its_trailing_work()

        prewarmed = await get_execution_cache().acquire(scope_key, "prewarm-fingerprint", build_prewarmed_unit, reuse_parked=True)
        trailing_work.set()
        await ending

    assert prewarm_builds == []
    assert prewarmed.skill_agent is chat.built[0]


@pytest.mark.parametrize(
    ("events", "parks"),
    [
        pytest.param([_INTERRUPT], True, id="tool approval request"),
        pytest.param([{"type": "approval_required", "data": {"action_type": "shell_execute"}}], True, id="approval required"),
        pytest.param([{"type": "clarification_required", "data": {"question": "Which file?"}}], True, id="clarification"),
        pytest.param([_INTERRUPT, _MESSAGE], True, id="events after the interrupt do not undo it"),
        pytest.param([{"type": "approval_required", "data": {"action_type": "tool_stuck"}}], False, id="loop guard pause"),
        pytest.param([_MESSAGE], False, id="plain answer"),
    ],
)
@pytest.mark.asyncio
async def test_only_a_turn_that_ends_waiting_for_an_answer_parks_its_unit(events: list[_ScriptItem], parks: bool) -> None:
    with _pooled_chat(events, [_MESSAGE]) as chat:
        await _run_turn(_wrapper("model-a"), "open the page")
        await _run_turn(_wrapper("model-b"), Command(resume={"approved": True}))

    assert (len(chat.built) == 1) is parks


async def _turn_completes(wrapper: GeneralAgent) -> None:
    await _run_turn(wrapper)


async def _turn_fails(wrapper: GeneralAgent) -> None:
    with pytest.raises(RuntimeError, match="model unavailable"):
        await _run_turn(wrapper)


async def _turn_is_cancelled(wrapper: GeneralAgent) -> None:
    turn = asyncio.create_task(_run_turn(wrapper))
    await _let_tasks_run()
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn


async def _consumer_closes_the_stream_then_finalizes(wrapper: GeneralAgent) -> None:
    stream = _stream(wrapper, "hello")
    await _read_to_the_interrupt(stream)
    await stream.aclose()
    await _finalize(wrapper)


async def _read_to_the_interrupt(stream: AsyncGenerator[dict[str, object], None]) -> None:
    async for event in stream:
        if event == _INTERRUPT:
            return


@pytest.mark.parametrize(
    ("run", "end_turn"),
    [
        pytest.param([_INTERRUPT], _turn_completes, id="completes"),
        pytest.param([_INTERRUPT, RuntimeError("model unavailable")], _turn_fails, id="fails"),
        pytest.param([_INTERRUPT, _STALL], _turn_is_cancelled, id="is cancelled"),
        pytest.param([_INTERRUPT], _consumer_closes_the_stream_then_finalizes, id="consumer closes the stream first"),
    ],
)
@pytest.mark.asyncio
async def test_the_unit_goes_back_to_the_cache_once_and_under_the_turn_guard(
    run: list[_ScriptItem], end_turn: Callable[[GeneralAgent], Awaitable[None]]
) -> None:
    with _pooled_chat(run), _recorded_hand_backs() as hand_backs:
        await end_turn(_wrapper("model-a"))

    assert hand_backs == [("refresh_unit", True), ("release(parked=True)", True)]


@pytest.mark.asyncio
async def test_a_finalize_that_comes_before_the_stream_is_closed_hands_the_unit_back_itself() -> None:
    """The gateway and the stream loop leave a stream they stop reading open until it is collected, and the request
    finalizes in the meantime: the stream is still inside the guard then, and its late close hands nothing back again."""
    with _pooled_chat([_INTERRUPT]), _recorded_hand_backs() as hand_backs:
        wrapper = _wrapper("model-a")
        stream = _stream(wrapper, "hello")
        await _read_to_the_interrupt(stream)
        await _finalize(wrapper)

        assert hand_backs == [("refresh_unit", True), ("release(parked=True)", True)]
        await stream.aclose()

    assert len(hand_backs) == 2


@pytest.mark.parametrize("awaits_answer", [True, False])
@pytest.mark.asyncio
async def test_finalize_settles_a_unit_its_pipeline_run_never_handed_back_with_the_verdict_the_run_recorded(
    awaits_answer: bool,
) -> None:
    wrapper = _wrapper("model-a")
    wrapper.agent = skill_agent_mock()
    wrapper._turn_awaits_answer = awaits_answer

    with _recorded_hand_backs() as hand_backs:
        await _finalize(wrapper)

    assert hand_backs == [("refresh_unit", False), (f"release(parked={awaits_answer})", False)]
    assert wrapper.agent is None


@pytest.mark.asyncio
async def test_finalize_leaves_a_unit_its_pipeline_run_already_handed_back() -> None:
    wrapper = _wrapper("model-a")
    wrapper.agent = skill_agent_mock()
    wrapper._unit_handed_back = True

    with _recorded_hand_backs() as hand_backs:
        await _finalize(wrapper)

    assert hand_backs == []
    assert wrapper.agent is None


@pytest.mark.asyncio
async def test_each_run_of_a_wrapper_hands_its_unit_back_with_its_own_verdict() -> None:
    """Swarm fission runs a wrapper's agent in several segments, each through the pipeline."""
    with _pooled_chat([_INTERRUPT], [_MESSAGE]), _recorded_hand_backs() as hand_backs:
        wrapper = _wrapper("model-a")
        for _ in range(2):
            async for _event in _stream(wrapper, "hello"):
                pass
        await _finalize(wrapper)

    assert hand_backs == [
        ("refresh_unit", True),
        ("release(parked=True)", True),
        ("refresh_unit", True),
        ("release(parked=False)", True),
    ]


@pytest.mark.asyncio
async def test_a_run_answered_by_a_forced_external_agent_takes_no_unit_and_writes_nothing_back() -> None:
    """Such a run is handed to the external agent before the pipeline reaches the pool, so only the turn-end mark is left."""

    async def external_agent(*_args: object, **_kwargs: object) -> AsyncGenerator[dict[str, object], None]:
        yield _MESSAGE

    with (
        _pooled_chat() as chat,
        _recorded_hand_backs() as hand_backs,
        patch("app.ai_agents.general_agent.stream_pipeline.stream_forced_delegate", external_agent),
    ):
        wrapper = _wrapper("model-a")
        forced_stream = execute_stream_pipeline(
            wrapper, query="hello", chat_id=_CHAT, extra_context=_POOLED, force_external_agent="claude-code"
        )
        await _end_turn(wrapper, forced_stream)

    assert chat.built == []
    assert hand_backs == [("release(parked=False)", False)]
