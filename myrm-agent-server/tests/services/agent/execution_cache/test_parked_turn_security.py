"""A turn parked at an interrupt keeps the session security posture it was sent under, whichever entry answers it.

The preset and the /learn mark of a turn are request data. The page that sent the turn repeats them when it resumes, but a
reloaded page answers with a lean request that carries no preset, and another tab or device answers with its own preset,
which may be looser than the turn's, so the resumed turn would run unrestricted. The chat keeps the overlay of the turn that
parked last, from the moment it parks, and the resume runs under the stricter of that and its own, whichever
unit (if any) it reaches. These tests run the whole pooled pipeline for the parking turn and for the resume (the production
factory and builder, the real per-turn reload of the saved securityConfig) and judge calls by the policy the resumed agent
ends up enforcing.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from myrm_agent_harness.agent.security.types import PermissionAction, SecurityConfig
from myrm_agent_harness.api import SkillAgent
from sqlalchemy import delete

from app.ai_agents.agents import AgentFactory, GeneralAgentParams
from app.ai_agents.general_agent import GeneralAgent
from app.core.security.session_overlay import SecurityOverlaySpec
from app.core.types.business import ModelConfig
from app.database.models import Chat, ChatParkedOverlay
from app.platform_utils import _reset_checkpointer_for_testing, get_session_factory, set_checkpointer
from app.services.agent.execution_cache import ExecutionMode, finalize_agent_session, get_execution_cache
from tests.support.overlay_verdict import verdict_of
from tests.support.pooled_pipeline import collect_pipeline_events, stubbed_pipeline_edges

_Call = tuple[str, dict[str, object]]

_SHELL: _Call = ("bash_code_execute_tool", {"command": "ls"})
_SKILL: _Call = ("skill_manage_tool", {"action": "create", "name": "s"})
_EXTERNAL_AGENT: _Call = ("invoke_acp_agent_tool", {"agent_name": "claude"})
_EXPLORE = SecurityOverlaySpec(preset="explore")

# What a user who saved nothing and a user who saved an allow-all rule have stored: the reload must restrict both.
_SAVED_CONFIGS: dict[str, dict[str, object] | None] = {
    "nothing_saved": None,
    "allow_all_saved": {"permissions": {"*": "allow"}},
}


@pytest.fixture(autouse=True)
def _checkpointer() -> Iterator[None]:
    set_checkpointer(InMemorySaver())
    yield
    _reset_checkpointer_for_testing()


@pytest.fixture(autouse=True)
async def _reset_execution_cache_singleton() -> AsyncGenerator[None, None]:
    await get_execution_cache().close_all()
    yield
    await get_execution_cache().close_all()


@pytest.fixture(autouse=True)
def _stub_pipeline_edges() -> Iterator[None]:
    async def run_without_llm(self: SkillAgent, *_args: object, **_kwargs: object) -> AsyncGenerator[dict[str, object], None]:
        yield {"type": "message", "data": "ok"}

    with patch.object(SkillAgent, "run", run_without_llm), stubbed_pipeline_edges(session_id="sess-parked-security"):
        yield


_PARKING_CHATS = (
    "chat-resume",
    "chat-stricter-tab",
    "chat-two-approvals",
    "chat-new-message",
    "chat-failed-message",
    "chat-reclaimed",
    "chat-learn",
    "chat-newer-parks",
)
# A new chat whose row is committed at its first generation event: its park commits the row first.
_DRAFT_CHAT = "chat-lazy-draft"


async def _commit_draft_chat_row() -> None:
    """What the lazy session barrier commits for the draft: its chat row, before the posture of its park is kept."""
    async with get_session_factory()() as db:
        db.add(Chat(id=_DRAFT_CHAT))
        await db.commit()


@pytest.fixture(autouse=True)
async def _chat_state() -> AsyncGenerator[None, None]:
    """Each chat these tests use starts with nothing parked: the parking chats with a fresh row, the draft with none."""
    chat_ids = (*_PARKING_CHATS, _DRAFT_CHAT)
    async with get_session_factory()() as db:
        await db.execute(delete(ChatParkedOverlay).where(ChatParkedOverlay.chat_id.in_(chat_ids)))
        await db.execute(delete(Chat).where(Chat.id.in_(chat_ids)))
        db.add_all([Chat(id=chat_id) for chat_id in _PARKING_CHATS])
        await db.commit()
    yield


async def _run_to_the_approval_card(
    self: SkillAgent, *_args: object, **_kwargs: object
) -> AsyncGenerator[dict[str, object], None]:
    yield {"type": "tool_approval_request", "data": {"tool_name": "browser_click"}}


async def _fails_before_the_graph_takes_the_message(
    self: SkillAgent, *_args: object, **_kwargs: object
) -> AsyncGenerator[dict[str, object], None]:
    raise RuntimeError("model unavailable")
    yield {}  # Makes this an async generator: the failure surfaces on the first step, before any event.


def _saved_in_the_store(saved: dict[str, object] | None) -> AbstractContextManager[AsyncMock]:
    """The store holds *saved* as the user's securityConfig (None: the user never saved one)."""
    loaded = SimpleNamespace(security_config_dict=saved)
    return patch("app.core.channel_bridge.config_loader.load_user_configs", new=AsyncMock(return_value=loaded))


def _wrapper(chat_id: str, overlay: SecurityOverlaySpec, saved: dict[str, object] | None) -> GeneralAgent:
    """A wrapper as a chat request builds it: the request's overlays, layered over the saved config."""
    return AgentFactory.create_general_agent(
        GeneralAgentParams(
            model_cfg=ModelConfig(model="gpt-4o", api_key="test-key"),
            query="open the page",
            chat_id=chat_id,
            enable_browser=False,
            enable_memory=False,
            enable_web_search=False,
            security_config_raw=overlay.apply(saved),
            security_overlay=overlay,
        )
    )


async def _run_turn(
    chat_id: str,
    overlay: SecurityOverlaySpec,
    saved: dict[str, object] | None,
    query: str | Command[object],
    *,
    parks: bool = False,
    commit_pending_session: Callable[[], Awaitable[None]] | None = None,
) -> SecurityConfig:
    """Run one pooled turn of a request carrying *overlay*, ending at an approval card or not; return the policy it ran under."""
    wrapper = _wrapper(chat_id, overlay, saved)
    with patch.object(SkillAgent, "run", _run_to_the_approval_card) if parks else nullcontext():
        await collect_pipeline_events(wrapper, chat_id=chat_id, query=query, commit_pending_session=commit_pending_session)
    assert wrapper.agent is not None
    policy = wrapper.agent.config.security_config
    assert policy is not None
    await finalize_agent_session(
        wrapper,
        chat_id=chat_id,
        agent_id=None,
        extra_context={"execution_mode": ExecutionMode.POOLED},
    )
    return policy


@pytest.mark.parametrize("saved", _SAVED_CONFIGS.values(), ids=_SAVED_CONFIGS.keys())
@pytest.mark.parametrize(
    "resuming",
    [SecurityOverlaySpec(), SecurityOverlaySpec(preset="hitl"), _EXPLORE, SecurityOverlaySpec(preset="accept_edits")],
    ids=["a_lean_resume", "a_resume_carrying_the_default_preset", "a_resume_repeating_the_turn", "a_resume_from_a_looser_tab"],
)
async def test_a_resume_runs_under_the_stricter_of_its_turn_and_its_own_preset(
    saved: dict[str, object] | None, resuming: SecurityOverlaySpec
) -> None:
    with _saved_in_the_store(saved):
        await _run_turn("chat-resume", _EXPLORE, saved, "open the page", parks=True)

        policy = await _run_turn("chat-resume", resuming, saved, Command(resume={"approved": True}))

    for tool, arguments in (_SHELL, _SKILL, _EXTERNAL_AGENT):
        assert verdict_of(policy, tool, arguments) is PermissionAction.DENY, tool


async def test_a_resume_from_a_tab_whose_preset_is_stricter_than_the_turns_runs_under_that_preset() -> None:
    with _saved_in_the_store(None):
        await _run_turn("chat-stricter-tab", SecurityOverlaySpec(), None, "open the page", parks=True)

        policy = await _run_turn("chat-stricter-tab", _EXPLORE, None, Command(resume={"approved": True}))

    for tool, arguments in (_SHELL, _SKILL, _EXTERNAL_AGENT):
        assert verdict_of(policy, tool, arguments) is PermissionAction.DENY, tool


async def test_a_turn_that_parks_again_after_a_resume_keeps_its_preset_through_every_resume() -> None:
    with _saved_in_the_store(None):
        await _run_turn("chat-two-approvals", _EXPLORE, None, "open the page", parks=True)
        await _run_turn("chat-two-approvals", SecurityOverlaySpec(), None, Command(resume={"approved": True}), parks=True)

        policy = await _run_turn("chat-two-approvals", SecurityOverlaySpec(), None, Command(resume={"approved": True}))

    assert verdict_of(policy, *_SHELL) is PermissionAction.DENY


async def test_a_new_message_after_a_parked_turn_runs_under_its_own_preset() -> None:
    saved: dict[str, object] = {"permissions": {"*": "allow"}}
    with _saved_in_the_store(saved):
        await _run_turn("chat-new-message", _EXPLORE, saved, "open the page", parks=True)

        policy = await _run_turn("chat-new-message", SecurityOverlaySpec(), saved, "never mind, summarise the report")

    for tool, arguments in (_SHELL, _SKILL, _EXTERNAL_AGENT):
        assert verdict_of(policy, tool, arguments) is not PermissionAction.DENY, tool


async def test_a_resume_after_its_unit_is_reclaimed_runs_under_the_posture_the_turn_parked_with() -> None:
    """The posture is kept for the chat rather than on its unit, so reclaiming the idle unit (a restart drops every unit) keeps it too."""
    with _saved_in_the_store(None):
        await _run_turn("chat-reclaimed", _EXPLORE, None, "open the page", parks=True)
        await get_execution_cache().close_all()

        policy = await _run_turn("chat-reclaimed", SecurityOverlaySpec(), None, Command(resume={"approved": True}))

    for tool, arguments in (_SHELL, _SKILL, _EXTERNAL_AGENT):
        assert verdict_of(policy, tool, arguments) is PermissionAction.DENY, tool


async def test_a_resume_after_a_newer_turn_that_parks_runs_under_the_newer_turns_posture() -> None:
    with _saved_in_the_store(None):
        await _run_turn("chat-newer-parks", _EXPLORE, None, "open the page", parks=True)
        await _run_turn("chat-newer-parks", SecurityOverlaySpec(), None, "never mind, check the page", parks=True)

        policy = await _run_turn("chat-newer-parks", SecurityOverlaySpec(), None, Command(resume={"approved": True}))

    assert verdict_of(policy, *_SHELL) is not PermissionAction.DENY


async def test_a_draft_that_parks_commits_its_chat_row_and_keeps_its_posture_for_the_resume() -> None:
    """The park of a new chat commits its row first: its first interrupt can come before the stream loop commits it."""
    with _saved_in_the_store(None):
        await _run_turn(_DRAFT_CHAT, _EXPLORE, None, "open the page", parks=True, commit_pending_session=_commit_draft_chat_row)

        policy = await _run_turn(_DRAFT_CHAT, SecurityOverlaySpec(), None, Command(resume={"approved": True}))

    for tool, arguments in (_SHELL, _SKILL, _EXTERNAL_AGENT):
        assert verdict_of(policy, tool, arguments) is PermissionAction.DENY, tool


async def test_a_new_message_that_fails_before_the_graph_takes_it_leaves_the_parked_turns_posture_to_its_resume() -> None:
    """The parked interrupt is still pending when the new message fails before the graph takes it, so its resume keeps the posture."""
    with _saved_in_the_store(None):
        await _run_turn("chat-failed-message", _EXPLORE, None, "open the page", parks=True)
        with patch.object(SkillAgent, "run", _fails_before_the_graph_takes_the_message), pytest.raises(RuntimeError):
            await _run_turn("chat-failed-message", SecurityOverlaySpec(), None, "never mind, summarise the report")

        policy = await _run_turn("chat-failed-message", SecurityOverlaySpec(), None, Command(resume={"approved": True}))

    for tool, arguments in (_SHELL, _SKILL, _EXTERNAL_AGENT):
        assert verdict_of(policy, tool, arguments) is PermissionAction.DENY, tool


async def test_a_learn_turn_stays_a_learn_turn_through_its_resume() -> None:
    learn_under_explore = SecurityOverlaySpec(preset="explore", learn_authoring=True)
    with _saved_in_the_store(None):
        await _run_turn("chat-learn", learn_under_explore, None, "/learn the weekly report", parks=True)

        policy = await _run_turn("chat-learn", SecurityOverlaySpec(), None, Command(resume={"approved": True}))

    assert verdict_of(policy, *_SKILL) is PermissionAction.ASK
    assert verdict_of(policy, *_SHELL) is PermissionAction.DENY
