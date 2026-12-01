"""A chat thread in a real checkpointer, whose turns are prepared the way ``run_agent_loop`` prepares them.

[INPUT]
- agent._internals.skill_catalog_turn::CatalogDelivery, deliver_bound_skills_catalog, sync_bound_skills_for_resume (POS: the catalog step of a turn and of a HITL resume)
- agent._internals.turn_history::TurnHistory, resolve_turn_history (POS: whether a turn rebuilds the conversation or extends the thread)
- agent.skill_agent::SkillAgent (POS: the agent whose bound skills the catalog lists)
- agent.streaming.message_builder::build_messages (POS: the messages a turn starts from)
- runtime.checkpointing.factory::create_checkpointer (POS: the SQLite checkpointer a chat thread lives in)

[OUTPUT]
- THREAD_ID: the id of the chat thread
- HotBackend: a skill backend whose list a test changes between turns and can make fail
- skill / skills / bulky_skills: bound skills; ``bulky_skills`` render so large that a couple of dozen overflow the inline catalog
- skill_agent / built_agent: a ``SkillAgent`` over a backend; ``built_agent`` also has a graph and offers what a build over the backend's skills mounts
- tool_names / offers_search: the tools an agent holds and whether ``skill_search_tool`` is among them
- CatalogThread / catalog_thread: the thread; ``turn`` / ``send`` run one turn, ``resume`` syncs a HITL resume, ``compact`` replaces the thread with a summary, ``messages`` reads it
- text / block_count: what a thread message says and how many catalog blocks the messages carry

[POS]
Pytest-only helper shared by the per-turn catalog, search-index sync and resume tests. The thread lives in the real
SQLite checkpointer behind a one-node echo graph, so what a test reads is the thread a provider would see; a test states the skills and turns it needs and not how the thread, its
checkpointer and its graph are wired.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, TypedDict
from unittest.mock import AsyncMock, MagicMock

from langchain_core.messages import AIMessage, AnyMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph

from myrm_agent_harness.agent._internals.skill_catalog_turn import (
    CatalogDelivery,
    deliver_bound_skills_catalog,
    sync_bound_skills_for_resume,
)
from myrm_agent_harness.agent._internals.turn_history import TurnHistory, resolve_turn_history
from myrm_agent_harness.agent.base_agent import BaseAgent
from myrm_agent_harness.agent.meta_tools.discover_capability.discover_capability_tool import (
    sync_discover_capability_tool,
)
from myrm_agent_harness.agent.skill_agent import SkillAgent
from myrm_agent_harness.agent.streaming.message_builder import build_messages
from myrm_agent_harness.backends.skills.types import SkillMetadata
from myrm_agent_harness.runtime.checkpointing.factory import create_checkpointer

THREAD_ID = "chat_catalog"
_Graph = CompiledStateGraph[dict[str, list[AnyMessage]], None, dict[str, list[AnyMessage]], dict[str, list[AnyMessage]]]


class _State(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


async def _reply(state: _State) -> _State:
    return {"messages": [AIMessage(content="ok")]}


class HotBackend:
    """Hot-reloadable skill backend; ``failing`` makes every load raise."""

    def __init__(self, skills: list[SkillMetadata]) -> None:
        self.skills = list(skills)
        self.failing = False

    async def list_skills(self) -> list[SkillMetadata]:
        if self.failing:
            raise RuntimeError("backend down")
        return list(self.skills)


def skill(name: str) -> SkillMetadata:
    return SkillMetadata(name=name, description=f"{name} description", model_invocable=True, available=True)


def skills(count: int) -> list[SkillMetadata]:
    return [skill(f"bound_{index:02d}_skill") for index in range(count)]


def bulky_skills(count: int) -> list[SkillMetadata]:
    """Skills whose rendered entries are heavy enough that a couple of dozen overflow the inline token budget."""
    return [
        SkillMetadata(
            name=f"bound_{index:02d}_skill",
            description="detailed capability description " * 40,
            model_invocable=True,
            available=True,
        )
        for index in range(count)
    ]


def skill_agent(backend: HotBackend, checkpointer: BaseCheckpointSaver[str] | None = None) -> SkillAgent:
    """An agent over the backend; given the thread's checkpointer it can read the thread, as a run's agent can."""
    return SkillAgent(llm=AsyncMock(), skill_backend=backend, checkpointer=checkpointer)


def built_agent(backend: HotBackend, checkpointer: BaseCheckpointSaver[str] | None = None) -> SkillAgent:
    """An agent whose graph exists and offers what a build over the backend's skills mounts."""
    agent = skill_agent(backend, checkpointer)
    sync_discover_capability_tool(agent._tool_registry, skills=backend.skills)
    agent._cached_tools = agent._tool_registry.resolve()
    agent._agent = MagicMock()
    return agent


def tool_names(agent: SkillAgent) -> list[str]:
    return [tool.name for tool in agent._cached_tools or ()]


def offers_search(agent: SkillAgent) -> bool:
    return "skill_search_tool" in tool_names(agent)


def text(message: BaseMessage) -> str:
    assert isinstance(message.content, str)
    return message.content


def block_count(messages: list[BaseMessage]) -> int:
    return sum(text(message).count("<bound_skills") for message in messages)


@dataclass
class CatalogThread:
    """The thread of one chat and the record of its turns a ``replace`` turn feeds back."""

    saver: BaseCheckpointSaver[str]
    graph: _Graph
    record: list[list[str]] = field(default_factory=list)

    @property
    def config(self) -> RunnableConfig:
        return {"configurable": {"thread_id": THREAD_ID, "checkpoint_ns": ""}}

    async def messages(self) -> list[BaseMessage]:
        state = await self.graph.aget_state(self.config)
        return list(state.values.get("messages", []))

    async def send(self, agent: BaseAgent, messages: list[BaseMessage], history: TurnHistory) -> CatalogDelivery:
        """Deliver the catalog onto ``messages`` and run them through the thread."""
        delivery = await deliver_bound_skills_catalog(messages, agent, history)
        await self.graph.ainvoke({"messages": messages}, self.config)
        return delivery

    async def turn(self, agent: BaseAgent, message: str, *, mode: str) -> tuple[TurnHistory, CatalogDelivery]:
        history = await resolve_turn_history(self.saver, THREAD_ID, mode)
        messages = build_messages(message, self.record if history.feeds_history else None)
        delivery = await self.send(agent, messages, history)
        self.record.extend([["human", message], ["assistant", "ok"]])
        return history, delivery

    async def resume(self, agent: BaseAgent) -> None:
        await sync_bound_skills_for_resume(agent, THREAD_ID)

    async def compact(self, summary: str) -> None:
        """Replace the whole thread with a summary, the way a compaction replaces the messages it summarized."""
        await self.saver.adelete_thread(THREAD_ID)
        await self.graph.aupdate_state(
            self.config, {"messages": [HumanMessage(content=summary), AIMessage(content="ok")]}
        )


@asynccontextmanager
async def catalog_thread(tmp_path: Path) -> AsyncIterator[CatalogThread]:
    checkpointer, cleanup = await create_checkpointer(mode="sqlite", sqlite_db_path=str(tmp_path / "checkpoints.db"))
    try:
        graph = StateGraph(_State)
        graph.add_node("reply", _reply)
        graph.add_edge(START, "reply")
        graph.add_edge("reply", END)
        yield CatalogThread(saver=checkpointer, graph=graph.compile(checkpointer=checkpointer))
    finally:
        await cleanup()
