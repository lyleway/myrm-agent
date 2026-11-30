"""Kanban task routes: CRUD, transitions, and attachment persistence.

[INPUT]
app.api.kanban.http_common::router/get_kanban_service (POS: Kanban API 共享路由与 DTO 装配)
app.api.kanban.extra_repos::resolve_extra_repos (POS: 新建任务时校验它横跨的其余仓库)
app.api.kanban.routes.tasks_list::list_tasks (POS: 任务列表查询端点)
app.api.kanban.routes.skill_ids::validate_extra_skill_ids (POS: 任务技能 id 存在性校验)
app.api.kanban.routes.external_agent_gate::require_host_trust, require_host_trust_to_direct (POS: 外部 Agent 只对能以用户身份操作本机的连接开放：指定它，以及改写已在它上面的任务，含驳回理由）
app.services.kanban::KanbanService (POS: Kanban 业务编排)
app.services.workspace.workspace_path_policy::resolve_optional_workspace_path (POS: 任务工作目录与其他工作区入口共用的路径闸门)
app.services.kanban.task_attachment_ids::save_task_attachment_ids (POS: 任务附件 ID 持久化)
app.services.risk.refusal::reject_if_risky (POS: 拒绝风险规则拦下的任务标题 / 描述 / 验收标准 / 结果 / 移交说明 / 驳回理由 / 回收理由)

[OUTPUT]
Task-domain REST endpoints under /api/v1/kanban/tasks and /boards/{board_id}/tasks.

[POS]
Kanban Task 路由层。负责请求校验、错误映射和 service 调用装配，不承载业务编排。
"""

from __future__ import annotations

from typing import TypedDict

from fastapi import HTTPException, Request
from myrm_agent_harness.toolkits.kanban.types import (
    BlockKind,
    TaskPriority,
    TaskStatus,
)

from app.api.kanban.extra_repos import resolve_extra_repos
from app.api.kanban.http_common import (
    _task_response_with_attachments,
    get_kanban_service,
    router,
)
from app.api.kanban.routes.external_agent_gate import require_host_trust, require_host_trust_to_direct
from app.api.kanban.routes.skill_ids import (
    validate_extra_skill_ids as _validate_extra_skill_ids,
)
from app.api.kanban.schemas import (
    ApproveTaskRequest,
    PromoteRequest,
    PromoteResponse,
    ReclaimRequest,
    ReclaimResponse,
    RejectTaskRequest,
    TaskCreate,
    TaskMoveRequest,
    TaskResponse,
    TaskUpdate,
    UnmetParent,
)
from app.core.channel_bridge.config_loader import load_user_configs
from app.core.channel_bridge.model_resolver import validate_model_override
from app.services.kanban import DependencyUnmetError
from app.services.kanban.task_attachment_ids import save_task_attachment_ids as _save_task_attachment_ids
from app.services.risk.refusal import reject_if_risky
from app.services.workspace.workspace_path_policy import (
    WorkspacePathValidationError,
    resolve_optional_workspace_path,
    workspace_path_http_error,
)

# ---------------------------------------------------------------------------
# Task endpoints
# ---------------------------------------------------------------------------


def _criteria_texts(criteria: str | list[dict[str, str | int]] | None) -> list[str]:
    """Prose parts of completion criteria: the plain string, or the ``semantic`` entries of the list form.

    ``shell`` entries are commands to run, not text a model reads, so they are not screened.
    """
    if isinstance(criteria, str):
        return [criteria]
    if isinstance(criteria, list):
        return [str(entry["criteria"]) for entry in criteria if entry.get("type") == "semantic" and "criteria" in entry]
    return []


def _metadata_texts(metadata: dict[str, object] | None) -> list[str]:
    """Every string a handoff ``metadata`` mapping holds, nested lists and mappings included.

    The next agent receives the handoff as JSON (``context_builder``), so each string in it is text a model reads.
    """
    texts: list[str] = []
    pending: list[object] = [metadata]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return texts


class _TaskChanges(TypedDict, total=False):
    """The ``KanbanService.update_task`` keywords an edit sets; a key left out leaves that field as it is."""

    title: str | None
    description: str | None
    priority: TaskPriority | None
    completion_criteria: str | list[dict[str, str | int]] | None
    agent_id: str | None
    model_override: str | None
    external_agent: str | None
    extra_skill_ids: list[str] | None
    max_runtime_seconds: int | None
    result: str | None
    metadata: dict[str, object] | None
    require_approval: bool | None


@router.post("/boards/{board_id}/tasks", response_model=TaskResponse, status_code=201)
async def create_task(board_id: str, body: TaskCreate, request: Request) -> TaskResponse:
    if body.external_agent:
        require_host_trust(request)
    await reject_if_risky(
        body.title,
        body.description,
        *_criteria_texts(body.completion_criteria),
        session_id=board_id,
    )
    svc = get_kanban_service()
    board = await svc.get_board(board_id)
    if board is None:
        raise HTTPException(404, f"Board {board_id} not found")

    try:
        priority = TaskPriority(body.priority)
    except ValueError:
        priority = TaskPriority.NORMAL

    initial_status: TaskStatus | None = None
    if body.initial_status:
        try:
            initial_status = TaskStatus(body.initial_status)
        except ValueError:
            raise HTTPException(
                400,
                f"Invalid initial_status: {body.initial_status}",
            ) from None

    model_override: str | None = None
    if body.model_override:
        user_cfgs = await load_user_configs()
        err = validate_model_override(user_cfgs.providers_dict, body.model_override)
        if err:
            raise HTTPException(400, err)
        model_override = body.model_override

    if body.extra_skill_ids:
        await _validate_extra_skill_ids(body.extra_skill_ids)

    try:
        workspace_path = resolve_optional_workspace_path(body.workspace_path)
    except WorkspacePathValidationError as exc:
        raise workspace_path_http_error(exc, field="workspace_path") from exc
    extra_repos = resolve_extra_repos(body.extra_repos, working_folder=workspace_path or board.settings.default_workdir)

    try:
        task = await svc.add_task(
            board_id=board_id,
            title=body.title,
            description=body.description,
            priority=priority,
            parent_task_id=body.parent_task_id,
            agent_id=body.agent_id,
            model_override=model_override,
            external_agent=body.external_agent,
            external_permission_mode=body.external_permission_mode,
            max_retries=body.max_retries,
            depends_on=body.depends_on or None,
            extra_skill_ids=body.extra_skill_ids or None,
            completion_criteria=body.completion_criteria,
            initial_status=initial_status,
            max_runtime_seconds=body.max_runtime_seconds,
            workspace_path=workspace_path,
            branch=body.branch,
            extra_repos=extra_repos,
            goal_mode=body.goal_mode,
            goal_max_turns=body.goal_max_turns,
            require_approval=body.require_approval,
            metadata_patch=body.metadata,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if body.attachment_ids:
        await _save_task_attachment_ids(task.task_id, body.attachment_ids)

    if task.status == TaskStatus.TRIAGE and board.settings.auto_specify_on_create:
        outcome = await svc.specify_task(task.task_id, persist=True)
        if outcome.ok and outcome.persisted:
            refreshed = await svc.get_task(task.task_id)
            if refreshed is not None:
                task = refreshed
    return await _task_response_with_attachments(task)


@router.get("/tasks/{task_id}", response_model=TaskResponse)
async def get_task(task_id: str) -> TaskResponse:
    svc = get_kanban_service()
    task = await svc.get_task(task_id)
    if task is None:
        raise HTTPException(404, f"Task {task_id} not found")
    return await _task_response_with_attachments(task)


@router.patch("/tasks/{task_id}", response_model=TaskResponse)
async def update_task(task_id: str, body: TaskUpdate, request: Request) -> TaskResponse:
    await require_host_trust_to_direct(request, task_id, assigning=bool(body.external_agent))
    await reject_if_risky(
        body.title,
        body.description,
        body.result,
        *_criteria_texts(body.completion_criteria),
        session_id=task_id,
    )
    svc = get_kanban_service()
    priority: TaskPriority | None = None
    if body.priority:
        try:
            priority = TaskPriority(body.priority)
        except ValueError:
            pass

    try:
        changes: _TaskChanges = {
            "title": body.title,
            "description": body.description,
            "priority": priority,
            "completion_criteria": body.completion_criteria,
        }
        if "agent_id" in body.model_fields_set:
            changes["agent_id"] = body.agent_id
        if "model_override" in body.model_fields_set:
            value = body.model_override
            if value:
                user_cfgs = await load_user_configs()
                err = validate_model_override(user_cfgs.providers_dict, value)
                if err:
                    raise HTTPException(400, err)
            changes["model_override"] = value or None
        if "external_agent" in body.model_fields_set:
            changes["external_agent"] = body.external_agent or None
        if "extra_skill_ids" in body.model_fields_set:
            if body.extra_skill_ids:
                await _validate_extra_skill_ids(body.extra_skill_ids)
            changes["extra_skill_ids"] = body.extra_skill_ids
        if "max_runtime_seconds" in body.model_fields_set:
            changes["max_runtime_seconds"] = body.max_runtime_seconds
        if body.result is not None:
            changes["result"] = body.result
        if body.metadata is not None:
            changes["metadata"] = body.metadata
        if "require_approval" in body.model_fields_set:
            changes["require_approval"] = body.require_approval
        task = await svc.update_task(task_id, **changes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if task is None:
        raise HTTPException(404, f"Task {task_id} not found")

    if "attachment_ids" in body.model_fields_set:
        await _save_task_attachment_ids(task_id, body.attachment_ids or [])

    return await _task_response_with_attachments(task)


@router.post("/tasks/{task_id}/move", response_model=TaskResponse)
async def move_task(task_id: str, body: TaskMoveRequest) -> TaskResponse:
    await reject_if_risky(body.result, *_metadata_texts(body.metadata), session_id=task_id)
    try:
        target_status = TaskStatus(body.status)
    except ValueError:
        raise HTTPException(400, f"Invalid status: {body.status}") from None

    svc = get_kanban_service()
    try:
        block_kind: BlockKind | None = None
        if body.block_kind:
            try:
                block_kind = BlockKind(body.block_kind)
            except ValueError:
                raise HTTPException(400, f"Invalid block_kind: {body.block_kind}") from None
        task = await svc.move_task(
            task_id,
            target_status,
            force=body.force,
            block_kind=block_kind,
            blocked_reason=body.blocked_reason,
            scheduled_until=body.scheduled_until,
            result=body.result,
            metadata=body.metadata,
            assignee_agent_id=body.assignee_agent_id,
        )
    except DependencyUnmetError as exc:
        raise HTTPException(
            409,
            detail={
                "code": "deps_unmet",
                "unsatisfied": exc.unsatisfied,
                "unmet_parents": list(exc.unmet_details),
                "message": str(exc),
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if task is None:
        raise HTTPException(404, f"Task {task_id} not found")
    return await _task_response_with_attachments(task)


@router.post("/tasks/{task_id}/approve", response_model=TaskResponse)
async def approve_task(task_id: str, body: ApproveTaskRequest) -> TaskResponse:
    """Approve an IN_REVIEW task — marks it completed and releases dependents."""
    svc = get_kanban_service()
    try:
        task = await svc.approve_task(task_id, approver=body.approver)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if task is None:
        raise HTTPException(404, f"Task {task_id} not found")
    return await _task_response_with_attachments(task)


@router.post("/tasks/{task_id}/reject", response_model=TaskResponse)
async def reject_task(task_id: str, body: RejectTaskRequest, request: Request) -> TaskResponse:
    """Reject an IN_REVIEW task — sends it back to READY for rework."""
    await require_host_trust_to_direct(request, task_id)
    await reject_if_risky(body.reason, session_id=task_id)
    svc = get_kanban_service()
    try:
        task = await svc.reject_task(task_id, reason=body.reason, approver=body.approver)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if task is None:
        raise HTTPException(404, f"Task {task_id} not found")
    return await _task_response_with_attachments(task)


@router.post("/tasks/{task_id}/retry", response_model=TaskResponse)
async def retry_task(task_id: str) -> TaskResponse:
    """Retry a FAILED task — resets it to READY with a fresh retry budget.

    A task that is not FAILED is returned unchanged (idempotent double-submit).
    """
    task = await get_kanban_service().retry_task(task_id)
    if task is None:
        raise HTTPException(404, f"Task {task_id} not found")
    return await _task_response_with_attachments(task)


@router.post("/tasks/{task_id}/promote", response_model=PromoteResponse)
async def promote_task(task_id: str, body: PromoteRequest) -> PromoteResponse:
    svc = get_kanban_service()
    try:
        result = await svc.promote_task(task_id, force=body.force, reason=body.reason)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return PromoteResponse(
        promoted=result.promoted,
        forced=result.forced,
        reason=result.reason,
        unmet_parents=[UnmetParent(**p) for p in result.unmet_parents],
    )


@router.post("/tasks/{task_id}/reclaim", response_model=ReclaimResponse)
async def reclaim_task(task_id: str, body: ReclaimRequest) -> ReclaimResponse:
    await reject_if_risky(body.reason, session_id=task_id)
    svc = get_kanban_service()
    try:
        task = await svc.reclaim_task(
            task_id,
            reason=body.reason,
            new_agent_id=body.new_agent_id,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if task is None:
        raise HTTPException(404, f"Task {task_id} not found")
    return ReclaimResponse(reclaimed=True, task=await _task_response_with_attachments(task))


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: str) -> None:
    svc = get_kanban_service()
    deleted = await svc.delete_task(task_id)
    if not deleted:
        raise HTTPException(404, f"Task {task_id} not found")
