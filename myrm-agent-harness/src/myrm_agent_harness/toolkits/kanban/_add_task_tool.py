"""``kanban_add_task``: the orchestrator tool that puts a new task on a board.

[INPUT]
- .types::TaskStatus, TaskPriority, TaskEventKind, KanbanTask, KANBAN_SOURCE_CHAT_METADATA_KEY (POS: Kanban domain types.)
- .protocols::KanbanStore (POS: Protocols for the kanban toolkit.)
- .dispatcher::KanbanDispatcher (POS: Event-driven multi-task scheduler.)
- .kanban_agent_tools::find_task_by_idempotency_key (POS: Facade and shared helpers.)
- utils.runtime.progress_sink::announce_tool_result (POS: pushes a tool's result into the chat stream as its tool_end)

[OUTPUT]
- build_add_task_tool: Factory that returns the ``kanban_add_task`` tool.

[POS]
Orchestrator-scoped LLM tool that adds a task to a board. It announces every reply to the chat stream: the message's task
card (an added task) and the error mark on the step (a refused one) are read from it.
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool, tool

from myrm_agent_harness.toolkits.kanban.kanban_agent_tools import find_task_by_idempotency_key
from myrm_agent_harness.toolkits.kanban.types import (
    KANBAN_SOURCE_CHAT_METADATA_KEY,
    KanbanTask,
    TaskEventKind,
    TaskPriority,
    TaskStatus,
)
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.runtime.progress_sink import announce_tool_result

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
    from myrm_agent_harness.toolkits.kanban.protocols import KanbanStore

logger = get_agent_logger(__name__)


def build_add_task_tool(
    store: KanbanStore,
    dispatcher: KanbanDispatcher | None,
    *,
    default_board_id: str | None,
    agent_id: str | None,
    source_chat_id: str | None,
) -> BaseTool:
    """Build ``kanban_add_task`` over ``store``; a new task is announced to the dispatcher when there is one."""

    async def answer_add_task(answer: dict[str, object]) -> str:
        """What ``kanban_add_task`` replies; the chat stream gets the same text under the tool's own name, which the stream
        collector and the chat store match on to read the message's task card."""
        return await announce_tool_result(kanban_add_task.name, json.dumps(answer))

    # A string literal like every other kanban tool: the tools are counted from their ``@tool("kanban_…`` lines elsewhere.
    @tool("kanban_add_task")
    async def kanban_add_task(
        title: str,
        board_id: str = "",
        description: str = "",
        priority: str = "normal",
        parent_task_id: str = "",
        depends_on: str = "",
        max_retries: int = 3,
        max_runtime_seconds: int = 0,
        assign_agent_id: str = "",
        idempotency_key: str = "",
        skills: str = "",
        model: str = "",
        require_approval: bool = False,
    ) -> str:
        """Add a new task to the kanban board.

        Args:
            title: Task title (required).
            board_id: Target board (uses default if empty).
            description: Detailed task description.
            priority: Task priority: urgent, high, normal, or low (default: 'normal').
            parent_task_id: Parent task for hierarchy.
            depends_on: Comma-separated task IDs (not titles) this task depends on (e.g. 'task-1,task-2'). Use kanban_list_tasks to inspect existing task IDs.
            max_retries: Max retry attempts on failure.
            max_runtime_seconds: Per-task timeout in seconds (0 = system default).
            assign_agent_id: Agent to assign this task to.
            idempotency_key: Unique key to prevent duplicate creation on retry.
            skills: Comma-separated extra skills for this task only (e.g. "translation,security-audit").
            model: Per-task model override in 'provider/model' form (e.g. "anthropic/claude-sonnet-4"). Empty = inherit the agent profile default.
            require_approval: When true, the task lands in in_review after verification and waits for a human approve/reject before completion.
        """
        resolved_board_id = board_id or default_board_id or ""
        if not resolved_board_id:
            return await answer_add_task({"error": "board_id is required"})
        if not title:
            return await answer_add_task({"error": "title is required"})

        if idempotency_key:
            existing = await find_task_by_idempotency_key(
                store,
                resolved_board_id,
                idempotency_key,
            )
            if existing:
                return await answer_add_task({"status": "already_exists", "task": existing.to_dict()})

        board = await store.get_board(resolved_board_id)
        if board is None:
            return await answer_add_task({"error": f"Board {resolved_board_id} not found"})

        try:
            task_priority = TaskPriority(priority)
        except ValueError:
            task_priority = TaskPriority.NORMAL

        dep_ids = [d.strip() for d in depends_on.split(",") if d.strip()] if depends_on else []
        initial_status = TaskStatus.BACKLOG if dep_ids else TaskStatus.READY

        parsed_skills: list[str] = (
            list(dict.fromkeys(s for raw in skills.split(",") if (s := raw.strip()))) if skills else []
        )

        task = KanbanTask(
            task_id=uuid.uuid4().hex[:12],
            board_id=resolved_board_id,
            title=title,
            description=description,
            status=initial_status,
            priority=task_priority,
            agent_id=assign_agent_id or agent_id,
            parent_task_id=parent_task_id or None,
            max_runtime_seconds=(max_runtime_seconds if max_runtime_seconds > 0 else None),
            max_retries=max_retries,
            extra_skill_ids=parsed_skills,
            model_override=model or None,
            require_approval=require_approval,
        )

        if idempotency_key:
            if task.metadata is None:
                task.metadata = {}
            task.metadata["idempotency_key"] = idempotency_key

        if source_chat_id:
            if task.metadata is None:
                task.metadata = {}
            task.metadata[KANBAN_SOURCE_CHAT_METADATA_KEY] = source_chat_id

        saved = await store.save_task(task)
        await store.append_event(saved.task_id, TaskEventKind.CREATED)

        if dep_ids:
            valid_deps: list[str] = []
            for parent_id in dep_ids:
                parent = await store.get_task(parent_id)
                if parent is None:
                    logger.warning(
                        "Skipped dependency %s -> %s (parent not found)",
                        parent_id,
                        saved.task_id,
                    )
                    continue
                valid_deps.append(parent_id)
            for parent_id in valid_deps:
                try:
                    await store.add_edge(parent_id, saved.task_id)
                except ValueError as exc:
                    logger.warning("Skipped dependency %s -> %s: %s", parent_id, saved.task_id, exc)
            if not valid_deps and dep_ids:
                saved.status = TaskStatus.READY
                await store.save_task(saved)

        if dispatcher:
            dispatcher.emit("task_created", saved)
            dispatcher.wake()
        return await answer_add_task({"status": "added", "task": saved.to_dict()})

    return kanban_add_task
