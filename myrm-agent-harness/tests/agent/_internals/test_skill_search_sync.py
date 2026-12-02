"""The ``skill_search`` index follows the bound set, and the tool array of a continued thread only grows.

Once a catalog block of a thread named skills left out of the list, the model was sent to ``skill_search_tool``, so
every later turn of the thread keeps the tool, also after the bound set shrinks until everything is inline: a tool array
that loses a tool invalidates the provider cache of the whole prefix. A rebuilt conversation starts a new prefix and
decides afresh. The thread lives in the real SQLite checkpointer, because the thread is what an agent built after the
earlier turns learns the tool from. The compiled graph is stood in for by a mock whose recompilation is observed:
``test_skill_search_tool_offered.py`` reads what a real agent's model is offered.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest
from langchain_core.messages import HumanMessage

from myrm_agent_harness.agent._internals.skill_catalog_turn import deliver_bound_skills_catalog
from myrm_agent_harness.agent._internals.turn_history import TurnHistory
from myrm_agent_harness.agent.meta_tools.discover_capability import discover_capability_tool as discover_module
from myrm_agent_harness.agent.skill_agent.context import reset_bound_skills_receipt
from myrm_agent_harness.agent.skills.runtime.catalog_summary import L1_CATALOG_MAX_TOKENS, estimate_skill_entry_tokens
from myrm_agent_harness.backends.skills.types import SkillMetadata
from tests.support.catalog_thread import (
    CatalogThread,
    HotBackend,
    built_agent,
    bulky_skills,
    catalog_thread,
    offers_search,
    skill,
    skill_agent,
    skills,
    tool_names,
)

_SEARCH_TOOL = "skill_search_tool"
_REBUILD = "myrm_agent_harness.agent._internals.skill_catalog_turn.rebuild_agent_graph"


@pytest.fixture(autouse=True)
def _clean_receipt() -> Iterator[None]:
    reset_bound_skills_receipt()
    yield
    reset_bound_skills_receipt()


@pytest.fixture
async def thread(tmp_path: Path) -> AsyncIterator[CatalogThread]:
    async with catalog_thread(tmp_path) as chat:
        yield chat


@pytest.fixture
def rebuilds() -> Iterator[MagicMock]:
    """Stands in for the recompilation of the agent graph and records it."""
    with patch(_REBUILD) as spy:
        yield spy


class TestSkillSearchIndexSync:
    """The index is rebuilt when the bound set changed, not on every turn."""

    @staticmethod
    def _sync_spy() -> MagicMock:
        return MagicMock(wraps=discover_module.sync_discover_capability_tool)

    @pytest.mark.asyncio
    async def test_an_unchanged_bound_set_is_not_synced_again(self) -> None:
        agent = skill_agent(HotBackend(skills(3)))
        spy = self._sync_spy()
        with patch.object(discover_module, "sync_discover_capability_tool", spy):
            for _ in range(3):
                await deliver_bound_skills_catalog([HumanMessage(content="q")], agent, TurnHistory(mode="append"))

        assert spy.call_count == 1

    @pytest.mark.asyncio
    async def test_a_changed_bound_set_is_synced(self) -> None:
        backend = HotBackend(skills(3))
        agent = skill_agent(backend)
        spy = self._sync_spy()
        with patch.object(discover_module, "sync_discover_capability_tool", spy):
            await deliver_bound_skills_catalog([HumanMessage(content="q")], agent, TurnHistory(mode="append"))
            backend.skills[0] = SkillMetadata(
                name=backend.skills[0].name, description="reworded", model_invocable=True, available=True
            )
            await deliver_bound_skills_catalog([HumanMessage(content="q")], agent, TurnHistory(mode="append"))

        assert spy.call_count == 2


@pytest.mark.asyncio
async def test_a_continued_thread_that_outgrows_the_inline_catalog_gets_the_tool_and_it_is_reported(
    thread: CatalogThread,
) -> None:
    backend = HotBackend(skills(5))
    agent = skill_agent(backend)
    _, first = await thread.turn(agent, "one", mode="continue")

    backend.skills = bulky_skills(25)
    assert sum(estimate_skill_entry_tokens(bound) for bound in backend.skills) > L1_CATALOG_MAX_TOKENS
    _, grown = await thread.turn(agent, "two", mode="continue")
    _, steady = await thread.turn(agent, "three", mode="continue")

    assert not first.tools_changed
    assert grown.tools_changed
    assert grown.telemetry() == {"catalog_delivery": "update", "tools_signature_changes": 1}
    assert not steady.tools_changed
    assert offers_search(agent)


@pytest.mark.asyncio
async def test_a_continued_thread_keeps_the_tool_when_the_bound_set_shrinks(thread: CatalogThread) -> None:
    backend = HotBackend(bulky_skills(25))
    agent = skill_agent(backend)
    await thread.turn(agent, "one", mode="continue")
    names = tool_names(agent)
    assert _SEARCH_TOOL in names

    backend.skills = skills(5)
    _, shrunk = await thread.turn(agent, "two", mode="continue")
    _, steady = await thread.turn(agent, "three", mode="continue")

    assert shrunk.action == "update"
    assert tool_names(agent) == names
    assert shrunk.telemetry() == {"catalog_delivery": "update"}
    assert not steady.tools_changed


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["append", "replace"])
async def test_a_rebuilt_conversation_decides_afresh_and_drops_the_tool(thread: CatalogThread, mode: str) -> None:
    backend = HotBackend(bulky_skills(25))
    agent = skill_agent(backend)
    await thread.turn(agent, "one", mode="continue")
    assert offers_search(agent)

    backend.skills = skills(5)
    _, shrunk = await thread.turn(agent, "two", mode=mode)

    assert not offers_search(agent)
    assert not shrunk.tools_changed


@pytest.mark.asyncio
async def test_a_thread_that_was_never_sent_to_the_tool_does_not_get_it(thread: CatalogThread) -> None:
    backend = HotBackend(skills(5))
    agent = skill_agent(backend)
    await thread.turn(agent, "one", mode="continue")

    backend.skills = skills(8)
    _, drifted = await thread.turn(agent, "two", mode="continue")

    assert drifted.action == "update"
    assert not offers_search(agent)
    assert not drifted.tools_changed


@pytest.mark.asyncio
async def test_an_agent_built_after_the_shrink_gets_the_tool_the_thread_was_sent_to(thread: CatalogThread) -> None:
    await thread.turn(skill_agent(HotBackend(bulky_skills(25))), "one", mode="continue")

    rebuilt = skill_agent(HotBackend(skills(5)))
    _, delivery = await thread.turn(rebuilt, "two", mode="continue")

    assert offers_search(rebuilt)
    assert not delivery.tools_changed


@pytest.mark.asyncio
async def test_a_thread_another_agent_sent_to_the_tool_since_the_last_sync_gets_it(thread: CatalogThread) -> None:
    agent = skill_agent(HotBackend(skills(5)))
    await thread.turn(agent, "one", mode="replace")
    assert not offers_search(agent)

    await thread.turn(skill_agent(HotBackend(bulky_skills(25))), "two", mode="continue")
    await thread.turn(agent, "three", mode="continue")

    assert offers_search(agent)


@pytest.mark.asyncio
async def test_a_compaction_that_erased_the_blocks_keeps_the_tool_an_agent_still_offers(thread: CatalogThread) -> None:
    backend = HotBackend(bulky_skills(25))
    agent = skill_agent(backend)
    await thread.turn(agent, "one", mode="continue")

    backend.skills = skills(5)
    await thread.compact("summary of the conversation so far")
    _, delivery = await thread.turn(agent, "two", mode="continue")

    assert delivery.action == "update"
    assert offers_search(agent)
    assert not delivery.tools_changed


@pytest.mark.asyncio
async def test_the_kept_tool_searches_the_bound_set_of_the_turn(thread: CatalogThread) -> None:
    backend = HotBackend(bulky_skills(25))
    agent = skill_agent(backend)
    await thread.turn(agent, "one", mode="continue")

    backend.skills = [skill("kept_invoice_skill"), skill("another_skill")]
    await thread.turn(agent, "two", mode="continue")

    search = next(tool for tool in agent._cached_tools or () if tool.name == _SEARCH_TOOL)
    assert "kept_invoice_skill" in await search.ainvoke({"query": "kept_invoice_skill"})
    removed = await search.ainvoke({"query": "bound_07_skill"})
    assert "No capabilities found" in removed
    assert "All 2 bound skills" in removed
    assert "bound_07_skill description" not in removed


class TestGraphRecompilation:
    """The model is bound to the tools the graph was compiled with, so a tool that comes or goes recompiles it."""

    @pytest.mark.asyncio
    async def test_the_graph_is_compiled_again_when_the_tool_comes_and_not_when_it_stays(
        self, thread: CatalogThread, rebuilds: MagicMock
    ) -> None:
        backend = HotBackend(skills(5))
        agent = built_agent(backend)
        await thread.turn(agent, "one", mode="continue")
        assert rebuilds.call_count == 0

        backend.skills = bulky_skills(25)
        await thread.turn(agent, "two", mode="continue")
        await thread.turn(agent, "three", mode="continue")
        assert rebuilds.call_args_list == [call(agent)]

        backend.skills = skills(5)
        await thread.turn(agent, "four", mode="continue")
        assert rebuilds.call_count == 1

    @pytest.mark.asyncio
    async def test_an_agent_built_after_the_shrink_is_compiled_again_with_the_tool(
        self, thread: CatalogThread, rebuilds: MagicMock
    ) -> None:
        await thread.turn(skill_agent(HotBackend(bulky_skills(25))), "one", mode="continue")

        rebuilt = built_agent(HotBackend(skills(5)))
        assert not offers_search(rebuilt)
        await thread.turn(rebuilt, "two", mode="continue")

        assert offers_search(rebuilt)
        assert rebuilds.call_args_list == [call(rebuilt)]

    @pytest.mark.asyncio
    async def test_a_rebuilt_conversation_that_drops_the_tool_compiles_the_graph_again(
        self, thread: CatalogThread, rebuilds: MagicMock
    ) -> None:
        backend = HotBackend(bulky_skills(25))
        agent = built_agent(backend)
        await thread.turn(agent, "one", mode="continue")
        assert rebuilds.call_count == 0

        backend.skills = skills(5)
        await thread.turn(agent, "two", mode="replace")

        assert not offers_search(agent)
        assert rebuilds.call_args_list == [call(agent)]

    @pytest.mark.asyncio
    async def test_an_agent_that_was_never_built_has_no_graph_to_compile(
        self, thread: CatalogThread, rebuilds: MagicMock
    ) -> None:
        agent = skill_agent(HotBackend(bulky_skills(25)))
        assert agent._agent is None

        await thread.turn(agent, "one", mode="continue")

        assert offers_search(agent)
        assert rebuilds.call_count == 0
