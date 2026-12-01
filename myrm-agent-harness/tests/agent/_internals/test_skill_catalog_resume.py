"""A HITL resume refreshes the bound-skills receipt and the ``skill_search`` index and leaves the checkpoint alone.

The resumed turn continues the thread it paused in, so an agent built after the pause keeps the tool the thread's
catalog sent the model to, as a continued new-message turn does (``test_skill_search_sync.py``). The compiled graph is
stood in for by a mock whose recompilation is observed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from myrm_agent_harness.agent._internals import skill_catalog_turn
from myrm_agent_harness.agent._internals.skill_catalog_turn import sync_bound_skills_for_resume
from myrm_agent_harness.agent.base_agent import BaseAgent
from myrm_agent_harness.agent.skill_agent.context import get_bound_skills_receipt, reset_bound_skills_receipt
from tests.support.catalog_thread import (
    THREAD_ID,
    CatalogThread,
    HotBackend,
    built_agent,
    bulky_skills,
    catalog_thread,
    offers_search,
    skill,
    skill_agent,
    skills,
    text,
)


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
    with patch.object(skill_catalog_turn, "rebuild_agent_graph") as spy:
        yield spy


@pytest.mark.asyncio
async def test_a_resume_refreshes_the_receipt_and_never_touches_the_checkpoint() -> None:
    agent = skill_agent(HotBackend([skill("alpha_skill")]))
    agent._agent = MagicMock()

    await sync_bound_skills_for_resume(agent, THREAD_ID)

    assert [bound.name for bound in get_bound_skills_receipt()] == ["alpha_skill"]
    assert agent._agent.method_calls == []


@pytest.mark.asyncio
async def test_a_resume_with_a_failing_backend_reports_no_bound_skills() -> None:
    backend = HotBackend([skill("alpha_skill")])
    agent = skill_agent(backend)
    await sync_bound_skills_for_resume(agent, THREAD_ID)
    backend.failing = True

    await sync_bound_skills_for_resume(agent, THREAD_ID)

    assert get_bound_skills_receipt() == []


@pytest.mark.asyncio
async def test_a_resume_of_a_non_skill_agent_is_a_no_op() -> None:
    await sync_bound_skills_for_resume(MagicMock(spec=BaseAgent), THREAD_ID)

    assert get_bound_skills_receipt() == []


@pytest.mark.asyncio
async def test_a_bind_drift_during_a_pause_reaches_the_model_as_an_update_on_the_next_message(
    thread: CatalogThread,
) -> None:
    backend = HotBackend([skill("alpha_skill")])
    agent = skill_agent(backend)
    await thread.turn(agent, "one", mode="continue")
    prefix = [text(message) for message in await thread.messages()]

    agent._agent = MagicMock()
    backend.skills.append(skill("beta_skill"))
    await thread.resume(agent)

    assert agent._agent.method_calls == []
    assert [bound.name for bound in get_bound_skills_receipt()] == ["alpha_skill", "beta_skill"]

    _, delivery = await thread.turn(agent, "two", mode="continue")

    messages = await thread.messages()
    assert delivery.action == "update"
    assert [text(message) for message in messages[: len(prefix)]] == prefix
    assert "beta_skill" in text(messages[len(prefix)])


@pytest.mark.asyncio
async def test_a_resume_of_an_agent_built_after_the_shrink_keeps_the_tool_the_thread_was_sent_to(
    thread: CatalogThread, rebuilds: MagicMock
) -> None:
    await thread.turn(skill_agent(HotBackend(bulky_skills(25))), "one", mode="continue")

    rebuilt = built_agent(HotBackend(skills(5)), thread.saver)
    assert not offers_search(rebuilt)
    await thread.resume(rebuilt)

    assert offers_search(rebuilt)
    assert rebuilds.call_args_list == [call(rebuilt)]


@pytest.mark.asyncio
async def test_a_resume_does_not_mount_the_tool_for_a_thread_that_was_not_sent_to_it(
    thread: CatalogThread, rebuilds: MagicMock
) -> None:
    await thread.turn(skill_agent(HotBackend(skills(5))), "one", mode="continue")

    rebuilt = built_agent(HotBackend(skills(8)), thread.saver)
    await thread.resume(rebuilt)

    assert not offers_search(rebuilt)
    assert rebuilds.call_count == 0


@pytest.mark.asyncio
async def test_a_resume_reads_the_thread_when_the_agent_does_not_offer_the_tool(
    thread: CatalogThread, rebuilds: MagicMock
) -> None:
    await thread.turn(skill_agent(HotBackend(bulky_skills(25))), "one", mode="continue")
    agent = built_agent(HotBackend(skills(5)), thread.saver)

    with patch.object(
        skill_catalog_turn, "read_thread_messages", AsyncMock(wraps=skill_catalog_turn.read_thread_messages)
    ) as reads:
        await thread.resume(agent)

    assert reads.await_count == 1


@pytest.mark.asyncio
async def test_a_resume_does_not_read_the_thread_when_the_agent_offers_the_tool(
    thread: CatalogThread, rebuilds: MagicMock
) -> None:
    agent = built_agent(HotBackend(bulky_skills(25)), thread.saver)
    await thread.turn(agent, "one", mode="continue")

    with patch.object(
        skill_catalog_turn, "read_thread_messages", AsyncMock(wraps=skill_catalog_turn.read_thread_messages)
    ) as reads:
        await thread.resume(agent)

    assert reads.await_count == 0
    assert offers_search(agent)
