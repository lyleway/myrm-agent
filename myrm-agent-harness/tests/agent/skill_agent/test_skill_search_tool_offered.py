"""The tools a model is offered over the turns of a thread: ``skill_search_tool`` stays once the thread sent it there.

The model is bound to the tools its compiled graph was compiled with, and a change of that array invalidates the
provider cache of the whole prefix. Once a catalog block of a thread named skills left out of the list, the model was
told to use ``skill_search_tool``, so every later turn of the thread offers it, also after the bound set shrinks until
everything is inline and also to an agent that was built after the shrink. The tool is offered the turn the catalog
first names it, also to an agent whose graph was compiled before the bound set grew. A rebuilt conversation starts a new
prefix and decides afresh. The tests run real turns over a scripted model and read what each call is bound with.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langgraph.checkpoint.memory import MemorySaver

from myrm_agent_harness.agent._internals.skill_catalog_turn import sync_bound_skills_for_resume
from myrm_agent_harness.agent.skill_agent import SkillAgent, wait_all_background_tasks
from myrm_agent_harness.agent.types import AgentRuntimeConfig
from myrm_agent_harness.runtime.context.session.session_continuity import HISTORY_MODE_CONTEXT_KEY
from tests.support.catalog_thread import HotBackend, bulky_skills, skills
from tests.support.recording_model import RecordingModel

_CHAT_ID = "chat_search_tool_offered"
_SEARCH_TOOL = "skill_search_tool"


def _agent(backend: HotBackend, saver: MemorySaver, model: RecordingModel) -> SkillAgent:
    return SkillAgent(llm=model, skill_backend=backend, config=AgentRuntimeConfig(), checkpointer=saver)


async def _turn(agent: SkillAgent, tmp_path: Path, query: str, *, mode: str = "continue") -> None:
    context: dict[str, object] = {
        "workspaces_storage_root": str(tmp_path / "workspaces"),
        "session_id": _CHAT_ID,
        "chat_id": _CHAT_ID,
        HISTORY_MODE_CONTEXT_KEY: mode,
    }
    _ = [event async for event in agent.run(query, context=context)]
    await wait_all_background_tasks()


def _offered_each_call(model: RecordingModel) -> list[bool]:
    return [_SEARCH_TOOL in tools for tools in model.bound_tool_names]


@pytest.mark.asyncio
async def test_a_bound_set_that_shrinks_leaves_the_tool_array_of_a_continued_thread_unchanged(tmp_path: Path) -> None:
    saver, model = MemorySaver(), RecordingModel(responses=["ok"])
    backend = HotBackend(bulky_skills(25))
    agent = _agent(backend, saver, model)
    await _turn(agent, tmp_path, "one")
    await _turn(agent, tmp_path, "two")

    backend.skills = skills(5)
    await _turn(agent, tmp_path, "three")

    assert _offered_each_call(model) == [True, True, True]
    assert len(model.offered()) == 1


@pytest.mark.asyncio
async def test_an_agent_built_after_the_shrink_offers_the_tools_the_thread_was_served_with(tmp_path: Path) -> None:
    saver, model = MemorySaver(), RecordingModel(responses=["ok"])
    earlier = _agent(HotBackend(bulky_skills(25)), saver, model)
    await _turn(earlier, tmp_path, "one")
    await _turn(earlier, tmp_path, "two")

    later = _agent(HotBackend(skills(5)), saver, model)
    await _turn(later, tmp_path, "three")

    assert _offered_each_call(model) == [True, True, True]
    assert len(model.offered()) == 1


@pytest.mark.asyncio
async def test_a_bound_set_that_grows_is_offered_the_tool_on_the_turn_whose_catalog_names_it(tmp_path: Path) -> None:
    saver, model = MemorySaver(), RecordingModel(responses=["ok"])
    backend = HotBackend(skills(5))
    agent = _agent(backend, saver, model)
    await _turn(agent, tmp_path, "one")
    await _turn(agent, tmp_path, "two")

    backend.skills = bulky_skills(25)
    await _turn(agent, tmp_path, "three")

    assert _offered_each_call(model) == [False, False, True]
    assert _SEARCH_TOOL not in model.prompts[1]
    assert _SEARCH_TOOL in model.prompts[2]


@pytest.mark.asyncio
async def test_a_thread_that_was_never_sent_to_the_tool_is_not_offered_it(tmp_path: Path) -> None:
    saver, model = MemorySaver(), RecordingModel(responses=["ok"])
    backend = HotBackend(skills(5))
    agent = _agent(backend, saver, model)
    await _turn(agent, tmp_path, "one")

    backend.skills = skills(8)
    await _turn(agent, tmp_path, "two")

    assert _offered_each_call(model) == [False, False]
    assert len(model.offered()) == 1


@pytest.mark.asyncio
async def test_a_rebuilt_conversation_is_offered_the_tools_its_own_catalog_needs(tmp_path: Path) -> None:
    saver, model = MemorySaver(), RecordingModel(responses=["ok"])
    backend = HotBackend(bulky_skills(25))
    agent = _agent(backend, saver, model)
    await _turn(agent, tmp_path, "one")

    backend.skills = skills(5)
    await _turn(agent, tmp_path, "two", mode="replace")

    assert _offered_each_call(model) == [True, False]
    assert _SEARCH_TOOL not in model.prompts[1]


def _graph_tools(agent: SkillAgent) -> list[str]:
    """The tools the compiled graph binds the model to: the ``tools`` node holds exactly the compiled array."""
    assert agent._agent is not None
    return sorted(agent._agent.nodes["tools"].bound.tools_by_name)


@pytest.mark.asyncio
async def test_a_resume_of_an_agent_built_after_the_shrink_compiles_the_graph_with_the_tool(tmp_path: Path) -> None:
    saver, model = MemorySaver(), RecordingModel(responses=["ok"])
    await _turn(_agent(HotBackend(bulky_skills(25)), saver, model), tmp_path, "one")

    later = _agent(HotBackend(skills(5)), saver, model)
    await later._ensure_initialized()
    before = _graph_tools(later)
    assert _SEARCH_TOOL not in before

    await sync_bound_skills_for_resume(later, _CHAT_ID)

    assert _graph_tools(later) == sorted([*before, _SEARCH_TOOL])
