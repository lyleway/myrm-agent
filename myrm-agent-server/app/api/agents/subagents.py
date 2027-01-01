"""Subagent REST control plane for chat sessions.

[INPUT]
- services.agent.gateway::get_agent_gateway (POS: active agent session registry for streaming runs)
- sub_agents.session_tree::merge_active_subagent_children, cancel_active_children_for_session (POS: ACTIVE_SUBAGENTS registry SSOT)
- sub_agents.checkpoint.saver::SubagentCheckpointStorage (POS: interrupted subagent checkpoint persistence)
- services.risk.refusal::reject_if_risky (POS: refuses a steering message a risk rule holds)

[OUTPUT]
GET list / POST cancel-all / POST steer / POST cancel for /chats/{chat_id}/subagents

[POS]
Server HTTP facade for Task Tray observability and subagent control; delegates registry merge/cancel to harness session_tree.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from importlib import import_module
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Body, Path
from fastapi.responses import JSONResponse

from app.core.utils.response_utils import error_response, success_response
from app.services.agent.gateway import get_agent_gateway
from app.services.risk.refusal import reject_if_risky

if TYPE_CHECKING:
    from myrm_agent_harness.agent.sub_agents.manager import SubagentManager

logger = logging.getLogger(__name__)

router = APIRouter()

ACTIVE_SUBAGENTS: Mapping[str, SubagentManager] | None = None
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "SubagentCheckpointStorage": (
        "myrm_agent_harness.agent.sub_agents.checkpoint.saver",
        "SubagentCheckpointStorage",
    ),
}


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def _active_subagents() -> Mapping[str, SubagentManager]:
    registry = ACTIVE_SUBAGENTS
    if registry is None:
        from myrm_agent_harness.agent.sub_agents.manager import ACTIVE_SUBAGENTS as live

        registry = live
    return registry


@router.get("/{chat_id}/subagents")
async def list_subagents(
    chat_id: Annotated[str, Path(..., description="The chat session ID")],
) -> JSONResponse:
    """Get all active and checkpointed subagents for a given chat session."""
    from myrm_agent_harness.agent.sub_agents.checkpoint.saver import SubagentCheckpointStorage

    gateway = get_agent_gateway()
    info = gateway._session_info.get(chat_id)

    children_data: list[dict[str, object]] = []

    gateway_children: list[dict[str, object]] = []
    agent = info.agent() if info and info.agent else None
    if agent is not None and hasattr(agent, "subagent_manager"):
        gateway_children = agent.subagent_manager.list_children()

    from myrm_agent_harness.agent.sub_agents.session_tree import merge_active_subagent_children

    children_data.extend(merge_active_subagent_children(chat_id, gateway_children))

    storage = SubagentCheckpointStorage()
    try:
        checkpoints = await storage.list_checkpoints(session_id=chat_id)
        active_task_ids = {c.get("task_id") for c in children_data if isinstance(c, dict)}

        for c in checkpoints:
            if c.task_id not in active_task_ids:
                status = "interrupted" if c.interruption_reason else "checkpoint"
                node: dict[str, object] = {
                    "task_id": c.task_id,
                    "agent_type": c.agent_type,
                    "status": status,
                    "progress": c.progress,
                    "last_tool": c.last_tool,
                    "done": True,
                    "cancelled": True,
                }
                if c.interruption_reason:
                    node["interruption_reason"] = c.interruption_reason
                if c.recovery_attempts > 0:
                    node["recovery_attempts"] = c.recovery_attempts
                if c.task_description:
                    node["description"] = c.task_description
                children_data.append(node)
    except Exception:
        logger.exception("Failed to list subagent checkpoints for session %s", chat_id)

    return success_response(data=children_data)


@router.post("/{chat_id}/subagents/cancel-all")
async def cancel_all_subagents(
    chat_id: Annotated[str, Path(..., description="The chat session ID")],
) -> JSONResponse:
    """Cancel all running subagents for the current chat session."""
    from myrm_agent_harness.agent.sub_agents.session_tree import cancel_active_children_for_session

    gateway = get_agent_gateway()
    info = gateway._session_info.get(chat_id)

    cancelled = 0
    agent = info.agent() if info and info.agent else None
    if agent is not None and hasattr(agent, "cancel_all_children"):
        cancelled += agent.cancel_all_children()

    cancelled += cancel_active_children_for_session(chat_id)
    if cancelled == 0:
        return error_response(
            message=f"No running subagents found for chat session {chat_id}.",
            status_code=404,
        )

    return success_response(data={"cancelled": cancelled, "chat_id": chat_id})


@router.post("/{chat_id}/subagents/delegation/pause")
async def pause_delegation_for_session(
    chat_id: Annotated[str, Path(..., description="The chat session ID")],
) -> JSONResponse:
    """Pause new subagent spawns for this session (in-flight children continue)."""
    from myrm_agent_harness.agent.meta_tools.spawn_subagent.delegation_pause_gate import (
        pause_delegation,
    )

    pause_delegation(chat_id)
    return success_response(data={"paused": True, "chat_id": chat_id})


@router.post("/{chat_id}/subagents/delegation/resume")
async def resume_delegation_for_session(
    chat_id: Annotated[str, Path(..., description="The chat session ID")],
) -> JSONResponse:
    """Resume subagent spawns for this session."""
    from myrm_agent_harness.agent.meta_tools.spawn_subagent.delegation_pause_gate import (
        resume_delegation,
    )

    resume_delegation(chat_id)
    return success_response(data={"paused": False, "chat_id": chat_id})


@router.get("/{chat_id}/subagents/delegation/status")
async def delegation_pause_status(
    chat_id: Annotated[str, Path(..., description="The chat session ID")],
) -> JSONResponse:
    """Return whether delegation is paused for this session."""
    from myrm_agent_harness.agent.meta_tools.spawn_subagent.delegation_pause_gate import (
        delegation_pause_status as gate_status,
    )

    return success_response(data=gate_status(chat_id))


@router.post("/{chat_id}/subagents/{task_id}/steer")
async def steer_subagent(
    chat_id: Annotated[str, Path(..., description="The chat session ID")],
    task_id: Annotated[str, Path(..., description="The subagent task ID")],
    message: Annotated[str, Body(..., embed=True, description="The steering message")],
) -> JSONResponse:
    """Inject a steering message into a running subagent; a message a risk rule holds is refused first."""
    await reject_if_risky(message, session_id=chat_id)
    manager = _active_subagents().get(task_id)
    if not manager:
        return error_response(
            message=f"Subagent {task_id} is not running or not found in memory.",
            status_code=404,
        )

    success = manager.steer_child(task_id, message)
    if not success:
        return error_response(message=f"Failed to steer subagent {task_id}", status_code=400)

    return success_response(data={"steered": True, "task_id": task_id})


@router.post("/{chat_id}/subagents/{task_id}/cancel")
async def cancel_subagent(
    chat_id: Annotated[str, Path(..., description="The chat session ID")],
    task_id: Annotated[str, Path(..., description="The subagent task ID")],
) -> JSONResponse:
    """Cancel a running subagent."""
    manager = _active_subagents().get(task_id)
    if not manager:
        return error_response(
            message=f"Subagent {task_id} is not running or not found in memory.",
            status_code=404,
        )

    success = manager.cancel_child(task_id)
    if not success:
        return error_response(message=f"Failed to cancel subagent {task_id}", status_code=400)

    return success_response(data={"cancelled": True, "task_id": task_id})
