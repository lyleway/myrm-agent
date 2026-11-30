"""Orchestrator-scoped kanban tools — task lifecycle management.

6 tools: add_task, list_tasks, unblock, cancel_task, retry_task, revise_plan.
Board/task field edits and delete use server REST/GUI only — not LLM tools.

[INPUT]
- .types::TaskStatus, TaskEventKind, TaskRunOutcome (POS: Kanban domain types.)
- .protocols::KanbanStore (POS: Protocols for the kanban toolkit.)
- .dispatcher::KanbanDispatcher (POS: Event-driven multi-task scheduler.)
- .kanban_agent_tools::KANBAN_LIST_DEFAULT_LIMIT, KANBAN_LIST_MAX_LIMIT (POS: Facade and shared helpers.)
- ._add_task_tool::build_add_task_tool (POS: The ``kanban_add_task`` tool.)
- .retry::retry_failed_task (POS: Manual retry of FAILED tasks, shared with the dispatcher.)

[OUTPUT]
- build_orchestrator_tools: Factory that returns 6 orchestrator-scoped tools.

[POS]
Orchestrator-scoped kanban LLM tools (6 tools) for task lifecycle management; ``kanban_add_task`` is built by ``_add_task_tool.py``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool, tool

from myrm_agent_harness.toolkits.kanban._add_task_tool import build_add_task_tool
from myrm_agent_harness.toolkits.kanban.kanban_agent_tools import (
    KANBAN_LIST_DEFAULT_LIMIT,
    KANBAN_LIST_MAX_LIMIT,
)
from myrm_agent_harness.toolkits.kanban.retry import retry_failed_task
from myrm_agent_harness.toolkits.kanban.types import TaskEventKind, TaskRunOutcome, TaskStatus

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
    from myrm_agent_harness.toolkits.kanban.protocols import KanbanStore


def build_orchestrator_tools(
    store: KanbanStore,
    dispatcher: KanbanDispatcher | None,
    *,
    default_board_id: str | None = None,
    agent_id: str | None = None,
    source_chat_id: str | None = None,
) -> list[BaseTool]:
    """Build orchestrator-scoped tools (6 tools)."""

    @tool("kanban_list_tasks")
    async def kanban_list_tasks(
        board_id: str = "",
        status_filter: str = "",
        agent_id_filter: str = "",
        task_id: str = "",
        limit: int = KANBAN_LIST_DEFAULT_LIMIT,
        include_stats: bool = False,
    ) -> str:
        """List tasks on a board, or read a single task by ``task_id``.

        Args:
            board_id: Target board (uses default if empty).
            status_filter: Optional filter by task status: backlog, ready, running, blocked, in_review, completed, failed, archived.
            agent_id_filter: Optional filter by assigned agent ID.
            task_id: Read a specific task with its dependency tree and metadata (bypasses list filters).
            limit: Maximum tasks to return (default: 50, max: 200).
            include_stats: Include board summary and grouped task counts per status.
        """
        resolved_task_id = task_id.strip()
        if resolved_task_id:
            task = await store.get_task(resolved_task_id)
            if task is None:
                return json.dumps({"error": f"Task {resolved_task_id} not found"})
            parents = await store.list_parents(resolved_task_id)
            children = await store.list_children(resolved_task_id)
            deps_met = await store.are_dependencies_met(resolved_task_id)
            return json.dumps(
                {
                    "tasks": [task.to_dict()],
                    "count": 1,
                    "parents": parents,
                    "children": children,
                    "dependencies_met": deps_met,
                }
            )

        resolved_board_id = board_id or default_board_id or ""
        if not resolved_board_id:
            return json.dumps({"error": "board_id is required"})

        if limit < 1:
            return json.dumps({"error": "limit must be >= 1"})
        if limit > KANBAN_LIST_MAX_LIMIT:
            return json.dumps({"error": f"limit must be <= {KANBAN_LIST_MAX_LIMIT}"})

        status: TaskStatus | None = None
        if status_filter:
            try:
                status = TaskStatus(status_filter)
            except ValueError:
                return json.dumps({"error": f"Invalid status_filter: {status_filter}"})

        rows = await store.list_tasks(
            resolved_board_id,
            status=status,
            agent_id=agent_id_filter or None,
            source_chat_id=source_chat_id,
            limit=limit + 1,
        )
        truncated = len(rows) > limit
        tasks = rows[:limit]
        payload: dict[str, object] = {
            "tasks": [t.to_dict() for t in tasks],
            "count": len(tasks),
            "limit": limit,
            "truncated": truncated,
        }
        if include_stats:
            board = await store.get_board(resolved_board_id)
            if board is None:
                return json.dumps({"error": f"Board {resolved_board_id} not found"})
            status_counts = await store.count_tasks_grouped(resolved_board_id)
            payload["board"] = board.to_dict()
            payload["task_counts"] = status_counts
            payload["total_tasks"] = sum(status_counts.values())
        return json.dumps(payload)

    @tool("kanban_unblock")
    async def kanban_unblock(task_id: str, reason: str = "") -> str:
        """Unblock a BLOCKED task after human approval or external resolution.

        Clears block metadata and sets READY when dependencies are met. When
        dependencies are still open, the task moves to BACKLOG and the response
        uses ``status: waiting_on_dependencies`` (check ``dependencies_met``).

        Timed blocks automatically unblock when the time arrives; manual unblock
        is typically for human-blocked tasks or overriding blocks.

        Args:
            task_id: ID of the blocked task to unblock (required).
            reason: Explanation of why the task is being unblocked (optional).
        """
        if not task_id:
            return json.dumps({"error": "task_id is required"})

        task = await store.get_task(task_id)
        if task is None:
            return json.dumps({"error": f"Task {task_id} not found"})
        if task.status != TaskStatus.BLOCKED:
            return json.dumps({"error": f"Task is not blocked (status={task.status.value})"})

        board = await store.get_board(task.board_id)
        block_limit = board.settings.block_recurrence_limit if board else 2

        old_status = task.status
        if task.block_cycle_count >= block_limit:
            task.status = TaskStatus.TRIAGE
            task.blocked_reason = task.block_kind = task.scheduled_until = None
            task.consecutive_failures = 0
            task.error = f"Escalated to triage after {task.block_cycle_count} block cycles (limit {block_limit})"
            saved = await store.save_task(task)
            await store.append_event(
                task_id,
                TaskEventKind.UNBLOCKED,
                payload={
                    "from": old_status.value,
                    "to": TaskStatus.TRIAGE.value,
                    "source": "orchestrator",
                    "outcome": "escalated_to_triage",
                    "block_cycle_count": task.block_cycle_count,
                    **({"reason": reason.strip()} if reason.strip() else {}),
                },
            )
            if dispatcher:
                dispatcher.emit("task_escalated", saved)
                dispatcher.wake()
            return json.dumps(
                {
                    "status": "escalated_to_triage",
                    "block_cycle_count": task.block_cycle_count,
                    "task": saved.to_dict(),
                }
            )

        task.status = TaskStatus.READY
        task.blocked_reason = task.block_kind = task.scheduled_until = None
        task.consecutive_failures = 0
        task.error = ""
        if not await store.are_dependencies_met(task_id):
            task.status = TaskStatus.BACKLOG

        saved = await store.save_task(task)
        dependencies_met = await store.are_dependencies_met(task_id)
        outcome = "unblocked" if saved.status == TaskStatus.READY else "waiting_on_dependencies"
        event_payload: dict[str, object] = {
            "from": old_status.value,
            "to": saved.status.value,
            "source": "orchestrator",
            "dependencies_met": dependencies_met,
            "outcome": outcome,
        }
        if reason.strip():
            event_payload["reason"] = reason.strip()
        await store.append_event(task_id, TaskEventKind.UNBLOCKED, payload=event_payload)

        if dispatcher:
            dispatcher.emit("task_unblocked", saved)
            dispatcher.wake()

        return json.dumps(
            {
                "status": outcome,
                "dependencies_met": dependencies_met,
                "task": saved.to_dict(),
            }
        )

    @tool("kanban_cancel_task")
    async def kanban_cancel_task(task_id: str, reason: str = "") -> str:
        """Cancel a task by moving it to ARCHIVED.

        Cancels READY, BACKLOG, BLOCKED, or FAILED tasks immediately.
        For RUNNING tasks, also stops the worker execution.
        Cannot cancel COMPLETED, ARCHIVED, or tasks awaiting human review.

        Args:
            task_id: ID of the task to cancel (required).
            reason: Why this task is being cancelled.
        """
        if not task_id:
            return json.dumps({"error": "task_id is required"})

        task = await store.get_task(task_id)
        if task is None:
            return json.dumps({"error": f"Task {task_id} not found"})

        if task.status in (
            TaskStatus.COMPLETED,
            TaskStatus.ARCHIVED,
            TaskStatus.IN_REVIEW,
        ):
            return json.dumps({"error": f"Cannot cancel task in {task.status.value} state"})

        was_running = task.status == TaskStatus.RUNNING
        if was_running and dispatcher:
            await dispatcher.cancel_execution(task_id)

        old_status = task.status
        task.status = TaskStatus.ARCHIVED
        task.blocked_reason = task.block_kind = task.scheduled_until = None
        task.completed_at = datetime.now(UTC)
        saved = await store.save_task(task)

        if was_running:
            runs = await store.list_runs(task_id)
            for r in reversed(runs):
                if not r.is_finished:
                    await store.complete_run(
                        r.run_id,
                        TaskRunOutcome.RECLAIMED,
                        error="Cancelled by orchestrator",
                    )
                    break

        promoted_ids: list[str] = []
        for child_id in await store.list_children(task_id):
            child = await store.get_task(child_id)
            if child is None or child.status != TaskStatus.BACKLOG:
                continue
            if await store.are_dependencies_met(child_id):
                child.status = TaskStatus.READY
                await store.save_task(child)
                await store.append_event(
                    child_id,
                    TaskEventKind.PROMOTED,
                    payload={"trigger_task_id": task_id},
                )
                promoted_ids.append(child_id)

        event_payload: dict[str, object] = {
            "from": old_status.value,
            "source": "orchestrator",
            "was_running": was_running,
        }
        if reason.strip():
            event_payload["reason"] = reason.strip()
        await store.append_event(task_id, TaskEventKind.ARCHIVED, payload=event_payload)

        if dispatcher:
            dispatcher.emit("task_archived", saved)
            dispatcher.wake()

        result_payload: dict[str, object] = {
            "status": "cancelled",
            "was_running": was_running,
            "task": saved.to_dict(),
        }
        if promoted_ids:
            result_payload["promoted_children"] = promoted_ids

        return json.dumps(result_payload)

    @tool("kanban_retry_task")
    async def kanban_retry_task(
        task_id: str,
        description: str = "",
        reason: str = "",
    ) -> str:
        """Retry a FAILED task by resetting it to READY for re-execution.

        Clears failure counters and error state. Optionally update the
        description to give the worker better instructions.

        Args:
            task_id: ID of the failed task to retry (required).
            description: New description to replace the old one (optional).
            reason: Why this task is being retried.
        """
        if not task_id:
            return json.dumps({"error": "task_id is required"})

        if dispatcher:
            outcome = await dispatcher.retry_task(
                task_id, description=description, reason=reason, source="orchestrator"
            )
        else:
            outcome = await retry_failed_task(
                store, task_id, description=description, reason=reason, source="orchestrator"
            )

        if outcome.task is None:
            return json.dumps({"error": f"Task {task_id} not found"})
        if not outcome.applied:
            return json.dumps({"error": f"Only FAILED tasks can be retried (current: {outcome.task.status.value})"})

        return json.dumps({"status": "retried", "task": outcome.task.to_dict()})

    @tool("kanban_revise_plan")
    async def kanban_revise_plan(
        rationale: str,
        board_id: str = "",
        changes_json: str = "[]",
        add_edges_json: str = "[]",
        remove_edges_json: str = "[]",
    ) -> str:
        """Atomically revise the board DAG plan by adding, updating, or archiving tasks and adjusting edges.

        Args:
            rationale: Explanation of why the plan is being revised.
            board_id: Target board (uses default if empty).
            changes_json: JSON array of task changes, e.g. [{"action": "add", "title": "New step", "depends_on": ["task-1"]}, {"action": "remove", "task_id": "task-2"}].
            add_edges_json: JSON array of new edges as [["parent_id", "child_id"], ...].
            remove_edges_json: JSON array of edges to remove as [["parent_id", "child_id"], ...].
        """
        resolved_board_id = board_id or default_board_id or ""
        if not resolved_board_id:
            return json.dumps({"error": "board_id is required"})
        if not rationale:
            return json.dumps({"error": "rationale is required"})

        from myrm_agent_harness.toolkits.kanban.protocols import (
            PlanRevisionSpec,
            TaskRevisionItem,
        )

        try:
            raw_changes = json.loads(changes_json) if isinstance(changes_json, str) else changes_json
            raw_add_edges = json.loads(add_edges_json) if isinstance(add_edges_json, str) else add_edges_json
            raw_remove_edges = (
                json.loads(remove_edges_json) if isinstance(remove_edges_json, str) else remove_edges_json
            )
        except Exception as exc:
            return json.dumps({"error": f"Invalid JSON payload: {exc}"})

        parsed_items: list[TaskRevisionItem] = []
        for c in raw_changes:
            if not isinstance(c, dict):
                continue
            action = c.get("action", "add")
            tid = c.get("task_id")
            title = c.get("title")
            desc = c.get("description", "")
            agent = c.get("agent_id") or agent_id
            prio = c.get("priority", "normal")
            model = c.get("model", "")
            skills = c.get("skills", [])
            if isinstance(skills, str):
                skills = [s.strip() for s in skills.split(",") if s.strip()]
            deps = c.get("depends_on", [])
            if isinstance(deps, str):
                deps = [d.strip() for d in deps.split(",") if d.strip()]
            parsed_items.append(
                TaskRevisionItem(
                    action=action,
                    task_id=tid,
                    title=title,
                    description=desc,
                    agent_id=agent,
                    priority=prio,
                    extra_skill_ids=tuple(skills),
                    model_override=model or None,
                    depends_on=tuple(deps),
                )
            )

        add_edges_tuples = tuple((e[0], e[1]) for e in raw_add_edges if isinstance(e, (list, tuple)) and len(e) >= 2)
        remove_edges_tuples = tuple(
            (e[0], e[1]) for e in raw_remove_edges if isinstance(e, (list, tuple)) and len(e) >= 2
        )

        spec = PlanRevisionSpec(
            board_id=resolved_board_id,
            rationale=rationale,
            author="orchestrator",
            task_changes=tuple(parsed_items),
            add_edges=add_edges_tuples,
            remove_edges=remove_edges_tuples,
        )

        outcome = await store.revise_plan(spec)
        if not outcome.ok:
            return json.dumps({"status": "failed", "reason": outcome.reason})

        if dispatcher:
            dispatcher.wake()

        return json.dumps(
            {
                "status": "applied",
                "added_task_ids": list(outcome.added_task_ids),
                "updated_task_ids": list(outcome.updated_task_ids),
                "removed_task_ids": list(outcome.removed_task_ids),
                "persisted": outcome.persisted,
            }
        )

    add_task = build_add_task_tool(
        store,
        dispatcher,
        default_board_id=default_board_id,
        agent_id=agent_id,
        source_chat_id=source_chat_id,
    )
    return [
        add_task,
        kanban_list_tasks,
        kanban_unblock,
        kanban_cancel_task,
        kanban_retry_task,
        kanban_revise_plan,
    ]
