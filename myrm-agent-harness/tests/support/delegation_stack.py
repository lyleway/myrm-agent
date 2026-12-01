"""A model's delegation as the shipped agent runs it: the real delegate tool over a real ``SubagentManager``.

[INPUT]
- agent._internals.base_agent_children_mixin::BaseAgentChildrenMixin (POS: the parent's spawn, wait and cancel surface)
- agent.sub_agents.checkpointer::close_subagent_checkpointer (POS: ends the worker thread of the shared SQLite saver)
- agent.sub_agents.manager::SubagentManager (POS: spawn, queue, wait and cleanup of children)
- agent.meta_tools.spawn_subagent.delegate_task_tool::create_delegate_task_tool (POS: the tool a model delegates with)
- agent.sub_agents.types (POS: the configuration, result and status of a child)

[OUTPUT]
- DelegatingParent: a parent agent with the real children surface over a real manager and no model of its own
- ScriptedChildren / scripted_children: what a child does once it runs (work for a set time, honour a stop or not), and
  what the manager saw of it (started, finished, stopped, how many ran at once)
- StaticCatalog: the agent types a delegation can name, each with a default configuration and an optional own timeout
- delegation_tool: the real ``delegate_task_tool`` of a parent
- delegate_turn / batch_turn: the model turn that makes one delegation per objective, or one batch of them

[POS]
Everything between the model's tool call and the child's run is the code a run executes; only the child's own work
(its model and tools) is scripted. A test of delegation that mocked the manager would show what the mock does, not what
a run does with the receipts, the queue, the clock or a stop.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool

from myrm_agent_harness.agent._internals.base_agent_children_mixin import BaseAgentChildrenMixin
from myrm_agent_harness.agent.meta_tools.spawn_subagent.delegate_task_tool import create_delegate_task_tool
from myrm_agent_harness.agent.sub_agents.checkpointer import close_subagent_checkpointer
from myrm_agent_harness.agent.sub_agents.manager import SubagentManager
from myrm_agent_harness.agent.sub_agents.types import SubagentConfig, SubAgentResult, SubAgentStatus
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

AGENT_TYPES = ("explore", "researcher", "coder")
_POLL_SECONDS = 0.01


class StaticCatalog:
    """Resolves each name in ``AGENT_TYPES`` to a default configuration (with ``timeout_seconds`` when given) and no other."""

    def __init__(self, timeout_seconds: int | None = None) -> None:
        self._timeout_seconds = timeout_seconds

    async def resolve(self, type_id: str) -> SubagentConfig | None:
        if type_id not in AGENT_TYPES:
            return None
        return SubagentConfig(system_prompt=type_id, timeout_seconds=self._timeout_seconds)

    async def list_available(self) -> list[str]:
        return list(AGENT_TYPES)


class DelegatingParent(BaseAgentChildrenMixin):
    """The parent of a run's children: the real spawn, wait and cancel surface over a real manager, without a model.

    A child that settles unwatched wakes the parent; the wakeups are recorded in ``woken`` instead of reaching a server.
    """

    session_id = "delegation-stack"

    def __init__(self) -> None:
        self._last_context: dict[str, object] = {"session_id": self.session_id}
        self.woken: list[str] = []
        with patch("myrm_agent_harness.agent.hooks.graceful_shutdown.get_shutdown_manager", return_value=MagicMock()):
            self._subagent_manager = SubagentManager(parent_agent=self)  # type: ignore[arg-type]

    async def trigger_async_wakeup(self, result: SubAgentResult) -> None:
        self.woken.append(result.task_id)

    async def settle(self) -> None:
        """Stop every child still running and let the wakeups the cleanup started run to the end.

        The shared checkpointer is closed as well: a delegation opens it, and a worker thread that is still answering a
        call when the test's event loop closes dies with an unhandled thread exception.
        """
        manager = self._subagent_manager
        manager.cancel_all(include_detached=True)
        await asyncio.gather(*manager.children.values(), return_exceptions=True)
        await asyncio.sleep(0)
        await asyncio.gather(*manager._background_tasks, return_exceptions=True)
        await close_subagent_checkpointer()


class ScriptedChildren:
    """What the children of one manager do once they run: work for ``seconds``, then succeed, unless stopped first.

    A child that ``heeds_stop`` ends at the next poll once its cancellation token or its manager's cancel flag is set;
    one that does not (a child waiting on a remote call) ends only when its task is cancelled. ``stopped`` lists the
    children that ended either way; ``peak`` is the most children that ran at the same time.
    """

    def __init__(self, seconds: float, *, heeds_stop: bool = True) -> None:
        self.seconds = seconds
        self.heeds_stop = heeds_stop
        self.started: list[str] = []
        self.finished: list[str] = []
        self.stopped: list[str] = []
        self.running = 0
        self.peak = 0

    async def run(
        self,
        *,
        task_id: str,
        agent_type: str,
        cancel_token: CancellationToken | None = None,
        cancel_flags: dict[str, bool] | None = None,
        **_: object,
    ) -> SubAgentResult:
        self.started.append(task_id)
        self.running += 1
        self.peak = max(self.peak, self.running)
        deadline = time.monotonic() + self.seconds
        try:
            while time.monotonic() < deadline:
                if self.heeds_stop and _stop_requested(task_id, cancel_token, cancel_flags):
                    self.stopped.append(task_id)
                    return _settled(task_id, agent_type, SubAgentStatus.CANCELLED)
                await asyncio.sleep(_POLL_SECONDS)
        except asyncio.CancelledError:
            self.stopped.append(task_id)
            raise
        finally:
            self.running -= 1
        self.finished.append(task_id)
        return _settled(task_id, agent_type, SubAgentStatus.COMPLETED)


def _stop_requested(task_id: str, token: CancellationToken | None, flags: dict[str, bool] | None) -> bool:
    """What a child's run reads between its turns: the request's cancellation token and the manager's cancel flag."""
    return (token is not None and token.is_cancelled) or bool(flags and flags.get(task_id))


def _settled(task_id: str, agent_type: str, status: SubAgentStatus) -> SubAgentResult:
    completed = status is SubAgentStatus.COMPLETED
    return SubAgentResult(
        success=completed,
        task_id=task_id,
        agent_type=agent_type,
        result="done" if completed else "",
        error="" if completed else "stopped",
        completed_at=time.time(),
        status=status,
    )


@contextmanager
def scripted_children(
    parent: DelegatingParent, seconds: float, *, heeds_stop: bool = True
) -> Iterator[ScriptedChildren]:
    """Every child of *parent* works for *seconds*; the queue, the clock and the cleanup around the run stay real."""
    children = ScriptedChildren(seconds, heeds_stop=heeds_stop)
    with patch.object(parent._subagent_manager._executor, "run_with_retry", children.run):
        yield children


def delegation_tool(parent: DelegatingParent, *, timeout_seconds: int | None = None) -> BaseTool:
    """The ``delegate_task_tool`` a run hands the model, over *parent*; its agent types time out after *timeout_seconds*."""
    return create_delegate_task_tool(parent, list, StaticCatalog(timeout_seconds))  # type: ignore[arg-type]


def delegate_turn(*objectives: str, wait: bool | None = None, agent_type: str = "explore") -> AIMessage:
    """One model turn with a ``delegate_task_tool`` call per objective (a turn's calls run together)."""
    return AIMessage(
        content="",
        tool_calls=[
            {
                "id": f"delegate-{objective}",
                "name": "delegate_task_tool",
                "args": {"mode": "single", "agent_type": agent_type, "objective": objective, "wait": wait},
            }
            for objective in objectives
        ],
    )


def batch_turn(*objectives: str, wait: bool | None = None, agent_type: str = "explore") -> AIMessage:
    """One model turn with a single ``delegate_task_tool`` call that delegates every objective as a batch."""
    tasks = [{"agent_type": agent_type, "objective": objective} for objective in objectives]
    return AIMessage(
        content="",
        tool_calls=[
            {
                "id": f"batch-{'-'.join(objectives)}",
                "name": "delegate_task_tool",
                "args": {"mode": "batch", "tasks": tasks, "wait": wait},
            }
        ],
    )
