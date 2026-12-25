from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.session_worktrees.errors import session_error
from app.api.session_worktrees.schemas import isolation_response
from app.core.security.host_trust import trust_zone_of
from app.core.utils.errors import internal_error, not_found_error, validation_error
from app.core.utils.response_utils import success_response
from app.database.connection import get_db
from app.schemas.responses import StandardSuccessResponse
from app.services.chat.chat_service import ChatService
from app.services.chat.chat_todo_sync import seed_todos_in_workspace
from app.services.chat.conversation_fork_manager import ConversationForkManager
from app.services.workspace.session_worktree.fork import isolate_forked_chat
from app.services.workspace.session_worktree.gate import setup_command_unavailable
from app.services.workspace.session_worktree.types import SessionWorktreeError

router = APIRouter()


class ForkConversationBody(BaseModel):
    message_index: int = Field(..., alias="message_index", description="0-based index, or -1 for last message")
    new_title: str | None = Field(None, alias="new_title")
    fork_mode: str = Field("full_clone", alias="fork_mode", description="full_clone or acceptance_verifier")
    acceptance_scope: str | None = Field(
        None,
        alias="acceptance_scope",
        description="Specific requirements or targets for acceptance audit",
    )
    isolate_workspace: bool = Field(
        False,
        alias="isolate_workspace",
        description="Give the branch a git worktree of its own for every repository it works in (full_clone only; "
        "a conversation that already works in worktrees always gives its branch worktrees)",
    )

    class Config:
        populate_by_name = True


async def _discard_fork(chat_id: str) -> None:
    """Take away a fork that was just made and cannot be used: out of the trash at once, with what it left behind."""
    await ChatService.delete_chat(chat_id)
    await ChatService.permanently_delete_chat(chat_id)


@router.post("/{chat_id}/fork", response_model=StandardSuccessResponse)
async def fork_conversation(
    chat_id: str,
    request: ForkConversationBody,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """Fork conversation from specific message index.

    Creates a new conversation branch with complete checkpoint state
    at the fork point. Preserves messages + agent_state + tool outputs.

    Request Body:
        - message_index (int): Message index to fork from (0-based, or -1 for last)
        - new_title (str, optional): Custom title for forked conversation
        - isolate_workspace (bool, optional): give the branch worktrees of its own (full_clone only)

    Returns:
        - new_chat_id (str): ID of newly created fork
        - parent_chat_id (str): Original conversation ID
        - fork_point (int): Message index where fork occurred
        - isolation (object | null): the branch's worktrees, when it has any

    A branch of a conversation that works in worktrees always gets worktrees of its own, cut from what the parent has
    committed in each; when it cannot get all of them the branch is discarded and the request is refused (409).
    The branch gets its own list file, written from the plan it holds at the fork point.

    """
    try:
        message_index = request.message_index
        new_title = request.new_title

        if message_index < -1:
            raise validation_error("message_index must be >= -1")
        if request.isolate_workspace and request.fork_mode != "full_clone":
            raise validation_error("isolate_workspace applies to full_clone only")

        if message_index == -1:
            last_index = await ConversationForkManager.get_last_message_index(db, chat_id)
            if last_index is None:
                raise validation_error("Chat has no messages to fork from")
            message_index = last_index

        result = await ConversationForkManager.fork_conversation(
            db=db,
            parent_chat_id=chat_id,
            message_index=message_index,
            new_title=new_title,
            fork_mode=request.fork_mode,
            acceptance_scope=request.acceptance_scope,
        )

        if not result.success:
            error_msg = result.error or "Fork failed"
            if "not found" in error_msg:
                raise not_found_error("Parent conversation")
            if "Invalid message_index" in error_msg or "only support" in error_msg:
                raise validation_error(error_msg)
            if "Checkpointer not initialized" in error_msg or "No checkpoint found" in error_msg:
                raise validation_error(error_msg)
            raise internal_error(
                operation="Fork conversation",
                exception=RuntimeError(error_msg),
            )

        isolation = None
        if request.fork_mode == "full_clone" and result.new_chat_id:
            try:
                isolation = await isolate_forked_chat(
                    chat_id,
                    result.new_chat_id,
                    requested=request.isolate_workspace,
                    with_command=setup_command_unavailable(trust_zone_of(http_request)) is None,
                )
            except SessionWorktreeError as exc:
                await _discard_fork(result.new_chat_id)
                raise session_error(exc) from exc

        # After the copies are cut: the list file lives under the workspace the fork ends up in.
        if result.new_chat_id:
            await seed_todos_in_workspace(result.new_chat_id)

        return success_response(
            data={
                "new_chat_id": result.new_chat_id,
                "parent_chat_id": result.parent_chat_id,
                "fork_point": result.fork_point,
                "isolation": isolation_response(isolation).model_dump(mode="json") if isolation else None,
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(operation="Fork conversation", exception=e) from e


@router.get("/{chat_id}/fork-info", response_model=StandardSuccessResponse)
async def get_fork_info(
    chat_id: str,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """Get fork relationship information for a conversation.

    Returns:
        - parent_chat_id (str | null): Parent conversation ID (if forked)
        - fork_point (int | null): Message index where fork occurred
        - children (list): List of child forks with {chat_id, title, created_at}

    """
    try:
        # Verify user has access to this chat
        chat = await ChatService.get_chat_metadata(chat_id)
        if not chat:
            raise not_found_error("Chat session")

        fork_info = await ConversationForkManager.get_fork_info(db, chat_id)

        return success_response(
            data={
                "parent_chat_id": fork_info.parent_chat_id,
                "fork_point": fork_info.fork_point,
                "root_chat_id": fork_info.root_chat_id,
                "depth": fork_info.depth,
                "children": [
                    {
                        "chat_id": child.chat_id,
                        "title": child.title,
                        "created_at": child.created_at,
                    }
                    for child in fork_info.children
                ],
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(operation="Get fork info", exception=e) from e
