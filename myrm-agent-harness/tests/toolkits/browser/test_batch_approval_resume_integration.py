"""Real-Chromium, real-LangGraph contract around an approval: no step runs twice, none runs unasked, none is asked in vain.

LangGraph resumes an interrupted tool by running it again from its first line, so a batch that asked a person in its
middle would repeat every step before that one: a second "Save" or "Add to cart" nobody asked for. Only the first step
of a batch may ask; a later step that needs a person is not run and the model is told to do it in a call of its own.
A click on an element the page already removed is answered "not found" at once: nobody is asked to approve it.
The page logs every action into a `data-events` attribute (the DOM is the one thing the page's scripts and Patchright's
isolated evaluation world share), and the tool runs in a one-node graph with a checkpoint, so the interrupt and the
resume are LangGraph's own. Run with: `pytest -m integration tests/toolkits/browser/test_batch_approval_resume_integration.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TypedDict

import pytest
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, Interrupt
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.exceptions import RefNotFoundError
from myrm_agent_harness.toolkits.browser.tools.interact import create_interact_tool
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._local_browser_session import local_session

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_PAGE = """<!DOCTYPE html><html><body data-events="">
<label>Your name <input></label>
<button onclick="note('save')">Save name</button>
<ul>
<li>Alpha <button onclick="removeRow(this, 'Alpha')">Remove</button></li>
<li>Beta <button onclick="removeRow(this, 'Beta')">Remove</button></li>
<li>Gamma <button onclick="removeRow(this, 'Gamma')">Remove</button></li>
</ul>
<script>
const note = (kind) => { document.body.dataset.events += kind + ','; };
function removeRow(button, name) { note('remove:' + name); button.closest('li').remove(); }
</script></body></html>"""
_APPROVE: Command[None] = Command(resume={"decision": "approve"})


class _State(TypedDict):
    answer: str


@dataclass(frozen=True)
class _Refs:
    name_field: str
    save: str
    remove: dict[str, str]


async def _open(session: BrowserSession) -> tuple[Page, _Refs]:
    """Load the page and read the refs a snapshot gives; the three Remove buttons come in row order."""
    page = session.get_active_page()
    await page.set_content(_PAGE)
    refs = (await session.snapshot(diff=False)).refs
    removes = [ref for ref, info in refs.items() if (info.role, info.name) == ("button", "Remove")]
    return page, _Refs(
        name_field=next(ref for ref, info in refs.items() if info.role == "textbox"),
        save=next(ref for ref, info in refs.items() if info.name == "Save name"),
        remove=dict(zip(("Alpha", "Beta", "Gamma"), removes, strict=True)),
    )


async def _events(page: Page) -> list[str]:
    return [event for event in (await page.evaluate("document.body.dataset.events")).split(",") if event]


def _agent_turn(tool: BaseTool, arguments: dict[str, object]) -> CompiledStateGraph[_State, None, _State, _State]:
    """A one-node graph that calls `tool` the way an agent turn does, with a checkpoint to resume from."""

    async def act(state: _State) -> _State:
        del state  # the tool call is the whole turn
        return {"answer": str(await tool.ainvoke(arguments))}

    graph = StateGraph(_State)
    graph.add_node("act", act)
    graph.add_edge(START, "act")
    graph.add_edge("act", END)
    return graph.compile(checkpointer=InMemorySaver())


def _asked_about(turn: Mapping[str, object]) -> str | None:
    """The name of the element the turn paused to ask about, or None when it did not pause."""
    pauses = turn.get("__interrupt__")
    if not pauses:
        return None
    assert isinstance(pauses, tuple | list)
    pause = pauses[0]
    assert isinstance(pause, Interrupt)
    payload = pause.value
    assert isinstance(payload, dict)
    assert payload["action_type"] == "high_risk_dom_action"
    return str(payload["element"]["name"])


async def test_a_high_risk_step_that_follows_others_is_not_asked_and_nothing_runs_twice() -> None:
    async with local_session() as session:
        page, refs = await _open(session)
        steps = [
            {"action": "fill", "ref": refs.name_field, "text": "Ada"},
            {"action": "click", "ref": refs.save},
            {"action": "click", "ref": refs.remove["Beta"]},
        ]
        turn = await _agent_turn(create_interact_tool(session), {"steps": steps}).ainvoke(
            {"answer": ""}, RunnableConfig(configurable={"thread_id": uuid.uuid4().hex})
        )

        assert _asked_about(turn) is None, (
            "a later step must not pause the call: resuming would repeat the steps before"
        )
        assert f"Step 3 (click {refs.remove['Beta']}): [APPROVAL_NEEDED]" in turn["answer"]
        assert await _events(page) == ["save"], "Save ran once and the refused Remove did not run"
        assert await page.locator("li").count() == 3


async def test_the_refused_step_asks_in_a_call_of_its_own_and_runs_once() -> None:
    async with local_session() as session:
        page, refs = await _open(session)
        app = _agent_turn(create_interact_tool(session), {"action": "click", "ref": refs.remove["Beta"]})
        config = RunnableConfig(configurable={"thread_id": uuid.uuid4().hex})

        paused = await app.ainvoke({"answer": ""}, config)
        assert _asked_about(paused) == "Remove"
        assert await _events(page) == [], "nothing runs before the person answers"

        resumed = await app.ainvoke(_APPROVE, config)
        assert _asked_about(resumed) is None
        assert await _events(page) == ["remove:Beta"]


async def test_the_first_step_of_a_batch_asks_and_the_batch_then_runs_each_step_once() -> None:
    async with local_session() as session:
        page, refs = await _open(session)
        steps = [{"action": "click", "ref": refs.remove["Alpha"]}, {"action": "click", "ref": refs.save}]
        app = _agent_turn(create_interact_tool(session), {"steps": steps})
        config = RunnableConfig(configurable={"thread_id": uuid.uuid4().hex})

        paused = await app.ainvoke({"answer": ""}, config)
        assert _asked_about(paused) == "Remove"
        assert await _events(page) == [], "the step that asks is the first, so nothing ran before the question"

        resumed = await app.ainvoke(_APPROVE, config)
        assert _asked_about(resumed) is None
        assert await _events(page) == ["remove:Alpha", "save"]


async def test_a_batch_asks_at_most_once_and_a_second_high_risk_step_waits_for_a_call_of_its_own() -> None:
    async with local_session() as session:
        page, refs = await _open(session)
        steps = [{"action": "click", "ref": refs.remove["Alpha"]}, {"action": "click", "ref": refs.remove["Gamma"]}]
        app = _agent_turn(create_interact_tool(session), {"steps": steps})
        config = RunnableConfig(configurable={"thread_id": uuid.uuid4().hex})

        assert _asked_about(await app.ainvoke({"answer": ""}, config)) == "Remove"
        resumed = await app.ainvoke(_APPROVE, config)

        assert _asked_about(resumed) is None
        assert f"Step 2 (click {refs.remove['Gamma']}): [APPROVAL_NEEDED]" in resumed["answer"]
        assert await _events(page) == ["remove:Alpha"], "Gamma stayed because nobody approved it"


async def test_nobody_is_asked_to_approve_a_click_on_an_element_the_page_already_removed() -> None:
    async with local_session() as session:
        page, refs = await _open(session)
        click = {"action": "click", "ref": refs.remove["Beta"]}
        app = _agent_turn(create_interact_tool(session), click)
        config = RunnableConfig(configurable={"thread_id": uuid.uuid4().hex})
        assert _asked_about(await app.ainvoke({"answer": ""}, config)) == "Remove"
        assert _asked_about(await app.ainvoke(_APPROVE, config)) is None
        assert await _events(page) == ["remove:Beta"]

        again = _agent_turn(create_interact_tool(session), click)
        with pytest.raises(RefNotFoundError, match=f"Ref not found: {refs.remove['Beta']}"):
            await again.ainvoke({"answer": ""}, RunnableConfig(configurable={"thread_id": uuid.uuid4().hex}))

        assert await _events(page) == ["remove:Beta"], "the removed row was neither asked about nor clicked again"
        assert await page.locator("li").count() == 2
