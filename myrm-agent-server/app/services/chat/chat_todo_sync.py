"""Session-tree bound todo state resolution and rewind synchronization service.

[INPUT]
- myrm_agent_harness.api::fold_branch_todo_state (POS: Branch state replayer)
- myrm_agent_harness.agent.meta_tools.progress.schemas::TodoStore (POS: Todo domain model)
- myrm_agent_harness.agent.meta_tools.progress.storage::read/write/delete todos (POS: Workspace storage, one list per chat)
- app.services.chat.chat_service::ChatService (POS: Chat message history facade)
- app.services.chat.effective_workspace::find_chat_workspace_root (POS: the workspace a chat's runs work in)
- app.services.chat.session_continuity_service::is_chat_in_use (POS: whether a turn runs in the chat, which then owns the plan file)

[OUTPUT]
- resolve_session_todo_store: The plan a chat shows: its list in the workspace, else the plan folded from its active branch
- branch_has_plan: Whether the active branch holds a plan; read before a history change
- sync_workspace_todos_for_active_branch: Realigns workspace progress file with the active branch after a history change; removes a plan the branch lost, keeps a file the branch never held, leaves the file of a running turn alone

[POS]
Provides service-layer business logic for the plan a chat shows (the list its agent reads and writes, with the
plan archived on the active conversation branch as the fallback)
and physical workspace alignment after conversation tree mutations (rewind, retry, undo, sibling switch, focus flush,
a save that replaces the messages of an existing chat).
A chat's list lives in the workspace its runs work in (a project's directory is shared by all its chats),
under the chat's own directory, so the sync never reads or rewrites another chat's list.
"""

from __future__ import annotations

import logging

from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import (
    delete_todos_sync_from_workspace,
    read_todos_sync_from_workspace,
    write_todos_sync_to_workspace,
)
from myrm_agent_harness.api import fold_branch_todo_state

from app.platform_utils.workspace_session import to_rest_chat_id
from app.services.chat.effective_workspace import find_chat_workspace_root

logger = logging.getLogger(__name__)


async def _resolve_workspace_root_safely(chat_id: str) -> str | None:
    """Workspace root the runs of a chat work in: its project's directory, its own workspace, or its sandbox."""
    try:
        root = await find_chat_workspace_root(chat_id)
    except Exception as exc:
        logger.warning("Failed to resolve workspace root for chat %s: %s", chat_id, exc)
        return None
    return str(root) if root is not None else None


async def _read_workspace_store(session_id: str) -> TodoStore | None:
    """The chat's own list in the workspace its runs work in; None when it has none or cannot be read."""
    chat_id = to_rest_chat_id(session_id)
    workspace_root = await _resolve_workspace_root_safely(chat_id) if chat_id else None
    if not chat_id or not workspace_root:
        return None
    try:
        return read_todos_sync_from_workspace(workspace_root, chat_id)
    except Exception as exc:
        logger.warning("Failed to read workspace todos for session %s: %s", session_id, exc)
        return None


async def _fold_branch_store(session_id: str) -> TodoStore | None:
    """The plan archived with the messages of the active conversation branch."""
    from app.services.chat.chat_service import ChatService

    try:
        messages = await ChatService.get_all_messages(session_id)
        return fold_branch_todo_state(messages) if messages else None
    except Exception as exc:
        logger.warning("Failed to fold todo state from conversation branch %s: %s", session_id, exc)
        return None


async def resolve_session_todo_store(session_id: str) -> TodoStore | None:
    """The plan a chat shows: its list in the workspace, else the plan archived on its active branch.

    The list is what the agent reads and writes, so it is what the user sees, and answering from it costs one file
    read instead of loading the conversation. A chat without a list (its workspace was recycled, or it was restored
    from an archive) shows the plan folded from the messages of its active branch.
    """
    store = await _read_workspace_store(session_id)
    return store if store is not None else await _fold_branch_store(session_id)


async def branch_has_plan(chat_id: str) -> bool:
    """Whether the active branch of the chat holds a plan, read before a history change.

    After a change, a branch without a plan is either one whose plan was rewound away or one that never had a plan in its
    messages; only the state before it tells the two apart. A read that fails answers False: the change goes on and the
    list stays as it is.
    """
    from app.services.chat.chat_service import ChatService

    try:
        return fold_branch_todo_state(await ChatService.get_all_messages(chat_id)) is not None
    except Exception as exc:
        logger.warning("Failed to read the plan of conversation branch %s before a history change: %s", chat_id, exc)
        return False


async def sync_workspace_todos_for_active_branch(chat_id: str, *, had_branch_plan: bool, caller_holds_chat: bool = False) -> None:
    """Realign the chat's workspace todos.json with the plan of its active branch after a history change.

    ``had_branch_plan`` is what ``branch_has_plan`` answered before the change. A rewind, retry, undo, sibling switch,
    focus flush or chat save can leave the file holding a plan the branch no longer has, and the next turn would load it
    and follow it. A chat whose plan lives only in its file (IM, scheduled tasks, chats older than the plan archive)
    has no plan on its branch before or after the change; its file is the only copy, so it stays, unless the change left
    the chat without messages: a flushed chat starts again from nothing, and so does its file.

    While a turn runs in the chat the file is that turn's: it has written its list there and its messages are not saved
    yet, so the branch cannot say what the list should be, and a realign would delete or replace it under the turn. The
    realign is skipped then. ``caller_holds_chat`` is for the one caller that holds the chat for the change itself (a
    rewind): its own hold is not a turn.
    """
    from app.services.chat.chat_service import ChatService
    from app.services.chat.session_continuity_service import is_chat_in_use

    try:
        rest_chat_id = to_rest_chat_id(chat_id)
        workspace_root = await _resolve_workspace_root_safely(rest_chat_id) if rest_chat_id else None
        if not rest_chat_id or not workspace_root:
            return

        messages = await ChatService.get_all_messages(chat_id)
        remaining_store = fold_branch_todo_state(messages) if messages else None

        # Asked last, with no await before the file is touched: no turn can start between the question and the write.
        if not caller_holds_chat and is_chat_in_use(rest_chat_id):
            logger.warning(
                "Plan file of chat %s not realigned after a history change: a turn runs in the chat and owns the file",
                chat_id,
            )
            return

        if remaining_store is not None and remaining_store.todos:
            write_todos_sync_to_workspace(workspace_root, remaining_store, rest_chat_id)
        elif had_branch_plan or not messages:
            delete_todos_sync_from_workspace(workspace_root, rest_chat_id)
        else:
            logger.debug("Keeping workspace todos for chat %s: its branch held no plan before the change", chat_id)
    except Exception as exc:
        logger.warning("Failed to sync workspace todos for active branch on chat %s: %s", chat_id, exc)


__all__ = [
    "branch_has_plan",
    "resolve_session_todo_store",
    "sync_workspace_todos_for_active_branch",
]
