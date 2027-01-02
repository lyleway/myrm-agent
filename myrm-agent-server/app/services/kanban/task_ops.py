"""Kanban task CRUD operations.

[INPUT]
- myrm_agent_harness.toolkits.kanban (POS: Kanban toolkit framework layer.)
- core.kanban.adapters::SqlAlchemyKanbanStore (POS: KanbanStore persistence adapter.)
- core.kanban.criteria::parse_criteria, reject_criteria_metadata_override (POS: strict shared criteria validation)
- event_publisher (POS: Kanban SSE event publishing helpers.)
- service_mixins.types (POS: Kanban service shared types.)

[OUTPUT]
- add_task, update_task, delete_task, bulk_update_tasks

[POS]
Task lifecycle operations: add, update, delete, and bulk update with event publishing. A task runs either on the
built-in worker (``agent_id``, ``model_override``, ``goal_mode`` shape that worker) or on an external agent of the user
(``external_agent``, which brings its own model and loop), never both; the pairing is checked here, where every writer passes.
How much that agent may do without asking (``external_permission_mode``) is fixed when the task is made, needs an
external agent, and starts over at ``safe`` whenever the task is handed to another one.
``completion_criteria`` is validated through the shared strict parser on create/update: omitted (``UNSET``) leaves the
field untouched, explicit null clears it on update, and empty arrays/blank strings/mixed bad items are rejected as a whole.
Executor reassignment or task deletion withdraws the task's pending approvals so waiting turns wake immediately.
"""

from __future__ import annotations

import copy
import logging
import uuid
from collections.abc import Awaitable, Callable

from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
from myrm_agent_harness.toolkits.kanban.types import (
    ExternalPermissionMode,
    KanbanTask,
    TaskEventKind,
    TaskPriority,
    TaskStatus,
)

from app.core.kanban.adapters import SqlAlchemyKanbanStore
from app.core.kanban.criteria import parse_criteria, reject_criteria_metadata_override
from app.services.kanban.event_publisher import publish_kanban_event
from app.services.kanban.service_mixins.types import UNSET, Sentinel
from app.services.kanban.task_approvals import withdraw_task_approvals

logger = logging.getLogger(__name__)

ValidateAgentId = Callable[[str], Awaitable[None]]
WakeDispatcher = Callable[[str], None]

_MAX_EXTERNAL_AGENT_CHARS = 255


def _checked_external_agent(
    external_agent: str | None, *, agent_id: str | None, model_override: str | None, goal_mode: bool
) -> str | None:
    """The agent name to store, or ``ValueError`` when it cannot pair with what shapes the built-in worker.

    A task on an external agent has no use for a Myrm agent, a model override or goal mode (the agent brings its own
    model and loop), so a task that names both would silently ignore one of them.
    """
    if external_agent is None:
        return None
    name = external_agent.strip()
    if not name or len(name) > _MAX_EXTERNAL_AGENT_CHARS:
        raise ValueError("external_agent must be a name of 1 to 255 characters")
    if agent_id or model_override or goal_mode:
        raise ValueError("external_agent cannot be combined with agent_id, model_override or goal_mode")
    return name


def _checked_permission_mode(mode: ExternalPermissionMode, *, external_agent: str | None) -> ExternalPermissionMode:
    """``mode`` when it can apply: letting an agent act unasked means nothing on a task that names none."""
    if mode != "safe" and external_agent is None:
        raise ValueError("external_permission_mode needs an external_agent")
    return mode


async def add_task(
    store: SqlAlchemyKanbanStore,
    dispatchers: dict[str, KanbanDispatcher],
    board_id: str,
    title: str,
    description: str = "",
    priority: TaskPriority = TaskPriority.NORMAL,
    parent_task_id: str | None = None,
    agent_id: str | None = None,
    model_override: str | None = None,
    max_retries: int = 3,
    depends_on: list[str] | None = None,
    extra_skill_ids: list[str] | None = None,
    completion_criteria: str | list[dict[str, str | int]] | None | Sentinel = UNSET,
    initial_status: TaskStatus | None = None,
    max_runtime_seconds: int | None = None,
    workspace_path: str | None = None,
    branch: str | None = None,
    goal_mode: bool = False,
    goal_max_turns: int | None = None,
    require_approval: bool = False,
    metadata_patch: dict[str, object] | None = None,
    external_agent: str | None = None,
    extra_repos: list[str] | None = None,
    external_permission_mode: ExternalPermissionMode = "safe",
    *,
    validate_agent_id: ValidateAgentId,
    wake_dispatcher: WakeDispatcher,
) -> KanbanTask:
    external_agent = _checked_external_agent(
        external_agent, agent_id=agent_id, model_override=model_override, goal_mode=goal_mode
    )
    external_permission_mode = _checked_permission_mode(external_permission_mode, external_agent=external_agent)
    if agent_id is not None:
        await validate_agent_id(agent_id)

    if initial_status is None:
        resolved_status = TaskStatus.BACKLOG if depends_on else TaskStatus.READY
    elif initial_status == TaskStatus.TRIAGE:
        resolved_status = TaskStatus.TRIAGE
    elif initial_status in (TaskStatus.READY, TaskStatus.BACKLOG, TaskStatus.BLOCKED):
        if initial_status == TaskStatus.READY and depends_on:
            resolved_status = TaskStatus.BACKLOG
        else:
            resolved_status = initial_status
    else:
        raise ValueError(f"initial_status must be one of TRIAGE/BACKLOG/READY/BLOCKED, got {initial_status}")

    reject_criteria_metadata_override(metadata_patch, field_name="metadata_patch")
    metadata: dict[str, object] = {}
    if not isinstance(completion_criteria, Sentinel) and completion_criteria is not None:
        parse_criteria(completion_criteria)
        metadata["completion_criteria"] = copy.deepcopy(completion_criteria)

    from app.services.agent.goals.goal_branch_stash import get_current_git_branch

    current_branch = await get_current_git_branch()
    if current_branch:
        metadata["branch"] = current_branch
    if metadata_patch:
        metadata.update(metadata_patch)

    task = KanbanTask(
        task_id=uuid.uuid4().hex[:12],
        board_id=board_id,
        title=title,
        description=description,
        status=resolved_status,
        priority=priority,
        agent_id=agent_id,
        model_override=model_override,
        external_agent=external_agent,
        external_permission_mode=external_permission_mode,
        parent_task_id=parent_task_id,
        workspace_path=workspace_path,
        branch=branch,
        extra_repos=list(extra_repos or []),
        max_runtime_seconds=max_runtime_seconds,
        goal_mode=goal_mode,
        goal_max_turns=goal_max_turns,
        require_approval=require_approval,
        extra_skill_ids=extra_skill_ids or [],
        max_retries=max_retries,
        metadata=metadata,
    )
    saved = await store.save_task(task)
    await store.append_event(saved.task_id, TaskEventKind.CREATED)

    if depends_on:
        valid_deps: list[str] = []
        for pid in depends_on:
            parent = await store.get_task(pid)
            if parent is None:
                logger.warning("Skipped dependency %s -> %s (parent not found)", pid, saved.task_id)
                continue
            valid_deps.append(pid)
        for pid in valid_deps:
            try:
                await store.add_edge(pid, saved.task_id)
            except ValueError:
                logger.warning(
                    "Skipped dependency %s -> %s (cycle detected)",
                    pid,
                    saved.task_id,
                )
        if not valid_deps and depends_on:
            saved.status = TaskStatus.READY
            saved = await store.save_task(saved)

    if board_id in dispatchers:
        wake_dispatcher(board_id)
    publish_kanban_event(board_id, saved.task_id, "created", title=saved.title)
    return saved


async def update_task(
    store: SqlAlchemyKanbanStore,
    task_id: str,
    *,
    title: str | None = None,
    description: str | None = None,
    priority: TaskPriority | None = None,
    agent_id: str | None | Sentinel = UNSET,
    model_override: str | None | Sentinel = UNSET,
    extra_skill_ids: list[str] | None | Sentinel = UNSET,
    max_runtime_seconds: int | None | Sentinel = UNSET,
    completion_criteria: str | list[dict[str, str | int]] | None | Sentinel = UNSET,
    result: str | None = None,
    metadata: dict[str, object] | None = None,
    require_approval: bool | None = None,
    external_agent: str | None | Sentinel = UNSET,
    validate_agent_id: ValidateAgentId,
) -> KanbanTask | None:
    task = await store.get_task(task_id)
    if task is None:
        return None
    reject_criteria_metadata_override(metadata, field_name="metadata")
    if not isinstance(completion_criteria, Sentinel) and completion_criteria is not None:
        parse_criteria(completion_criteria)
    if title is not None:
        task.title = title
    if description is not None:
        task.description = description
    if priority is not None:
        task.priority = priority
    old_agent_id: str | None = task.agent_id
    agent_changed = False
    old_external_agent = task.external_agent
    if not isinstance(agent_id, Sentinel):
        if agent_id is not None and agent_id != task.agent_id:
            await validate_agent_id(agent_id)
        if agent_id != task.agent_id:
            agent_changed = True
            task.consecutive_failures = 0
            task.error = ""
        task.agent_id = agent_id
    if not isinstance(model_override, Sentinel):
        task.model_override = model_override
    if not isinstance(external_agent, Sentinel):
        if external_agent != task.external_agent:
            task.consecutive_failures = 0
            task.error = ""
        task.set_external_agent(external_agent)
    executor_changed = agent_changed or task.external_agent != old_external_agent
    # The pairing is judged on what the task will be, whichever of the fields the caller touched.
    task.external_agent = _checked_external_agent(
        task.external_agent, agent_id=task.agent_id, model_override=task.model_override, goal_mode=task.goal_mode
    )
    if not isinstance(extra_skill_ids, Sentinel):
        task.extra_skill_ids = extra_skill_ids or []
    if not isinstance(max_runtime_seconds, Sentinel):
        task.max_runtime_seconds = max_runtime_seconds
    if not isinstance(completion_criteria, Sentinel):
        if completion_criteria is None:
            task.metadata.pop("completion_criteria", None)
        else:
            task.metadata["completion_criteria"] = copy.deepcopy(completion_criteria)
    edited_fields: list[str] = []
    if result is not None:
        task.result = result
        edited_fields.append("result")
    if metadata is not None:
        task.metadata.update(metadata)
        edited_fields.append("metadata")
    if require_approval is not None:
        if task.status in (
            TaskStatus.IN_REVIEW,
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.ARCHIVED,
        ):
            raise ValueError(
                f"require_approval can only be changed for active tasks "
                f"(TRIAGE/BACKLOG/READY/RUNNING/BLOCKED); current status is {task.status.value}"
            )
        task.require_approval = require_approval
        edited_fields.append("require_approval")
    saved = await store.save_task(task)
    publish_kanban_event(saved.board_id, task_id, "updated", title=saved.title)
    if agent_changed:
        await store.append_event(
            task_id,
            TaskEventKind.ASSIGNED,
            payload={
                "old_agent_id": old_agent_id,
                "new_agent_id": saved.agent_id,
            },
        )
    if edited_fields:
        await store.append_event(
            task_id,
            TaskEventKind.EDITED,
            payload={"fields": edited_fields},
        )
    if executor_changed:
        await withdraw_task_approvals(task_id, note="Withdrawn: task was reassigned")
    return saved


async def delete_task(store: SqlAlchemyKanbanStore, task_id: str) -> bool:
    task = await store.get_task(task_id)
    board_id = task.board_id if task else ""
    children_ids = await store.list_children(task_id)
    deleted = await store.delete_task(task_id)
    if deleted:
        await withdraw_task_approvals(task_id, note="Withdrawn: task was deleted")
    if deleted and children_ids:
        for child_id in children_ids:
            child = await store.get_task(child_id)
            if child is None or child.status != TaskStatus.BACKLOG:
                continue
            if await store.are_dependencies_met(child_id):
                child.status = TaskStatus.READY
                await store.save_task(child)
                await store.append_event(
                    child_id,
                    TaskEventKind.PROMOTED,
                    payload={"reason": "parent_deleted", "deleted_task_id": task_id},
                )
                publish_kanban_event(child.board_id, child_id, "promoted")
    if deleted and board_id:
        publish_kanban_event(board_id, task_id, "deleted")
    return deleted
