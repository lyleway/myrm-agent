"""Two web_fetch calls of one model turn, each storing a copy: each copy is announced with the id of its own call.

Run through langchain's real ``create_agent`` and the harness's real middleware chain, which is what sets the call id a
tool body reads; the tool body is the emitter under test, and the two calls run concurrently.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from langchain.agents import create_agent
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from myrm_agent_harness.agent._internals._agent_build import build_middlewares, create_registry
from myrm_agent_harness.agent._internals._agent_helpers import reset_all_guards
from myrm_agent_harness.agent.context_management.infra.evicted import (
    build_delivery_footer,
    emit_evicted_ref,
    persist_evicted_content,
)
from myrm_agent_harness.toolkits.web_fetch.processing import spill as spill_mod
from myrm_agent_harness.toolkits.web_fetch.processing.spill import (
    emit_web_fetch_evicted_ref,
    set_evicted_content_callbacks,
)


@tool("web_fetch_tool")  # type: ignore[misc]
async def _spilling_fetch(page: str) -> str:
    """Stands in for web_fetch_tool: announces the stored copy of ``page`` the way the real tool does."""
    # Yields to the other call, so both are inside their bodies before either announces.
    await asyncio.sleep(0.05)
    await emit_web_fetch_evicted_ref(f"web_fetch_{page}.md")
    return f"read {page}"


class _ScriptedModel(BaseChatModel):
    """Two web_fetch calls in the first turn, then a closing reply."""

    index: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _ScriptedModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.index += 1
        if self.index == 1:
            calls = [
                {"name": "web_fetch_tool", "args": {"page": "a"}, "id": "call-a", "type": "tool_call"},
                {"name": "web_fetch_tool", "args": {"page": "b"}, "id": "call-b", "type": "tool_call"},
            ]
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=calls))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="done"))])


@pytest.fixture(autouse=True)
def _evicted_wiring() -> Iterator[None]:
    """A run starts with its guards reset and the tool's emitter wired the way the agent runtime wires it."""
    reset_all_guards()
    previous = spill_mod._evicted_callbacks_var.get()
    set_evicted_content_callbacks(
        persist_fn=persist_evicted_content,
        build_footer_fn=build_delivery_footer,
        emit_ref_fn=emit_evicted_ref,
    )
    yield
    spill_mod._evicted_callbacks_var.set(previous)


@pytest.mark.asyncio
async def test_each_of_two_concurrent_calls_announces_its_copy_with_its_own_call_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    announced: list[dict[str, object]] = []

    async def _carry(event_type: str, payload: dict[str, object], **_kwargs: object) -> None:
        assert event_type == "tool_evicted_ref"
        announced.append(payload)

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", _carry)
    agent = create_agent(
        model=_ScriptedModel(),
        tools=[_spilling_fetch],
        middleware=build_middlewares(create_registry(), []),  # type: ignore[arg-type]
        checkpointer=InMemorySaver(),
    )

    await agent.ainvoke(
        {"messages": [HumanMessage("read both pages")]}, {"configurable": {"thread_id": "parallel-spill"}}
    )

    assert {(payload["evicted_ref"], payload["tool_call_id"]) for payload in announced} == {
        ("web_fetch_a.md", "call-a"),
        ("web_fetch_b.md", "call-b"),
    }
    assert {payload["tool_name"] for payload in announced} == {"web_fetch_tool"}
