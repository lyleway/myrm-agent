"""Reading and writing the copies a chat holds, and the folders of the chat row that point into them.

[INPUT]
- app.database.repositories.chat_worktree_repo::ChatWorktreeRepository (POS: the stored copies)
- app.database.repositories.chat_repo::ChatRepository (POS: the chat row the folders live on)
- app.database.factory::acquire_write_lock (POS: the SQLite write lock a read-then-write transaction takes first)

[OUTPUT]
- list_records / find_record / add_record / delete_record: the stored copies of a chat
- require_record / require_directory: a copy a request names, refused with a reason when it is not there
- orphaned_chat_ids: chats that are gone but still hold copies
- repoint_chat: move the chat's folders and drop a copy's record, in one transaction

[POS]
The only module of ``session_worktree`` that touches the database. The chat's folders and the list of its copies change
together or not at all: a chat that points into a copy nobody has recorded would leave a directory nothing can clean up.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import AsyncIterator, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.database.dto import ChatDTO, ChatWorktreeDTO
from app.database.factory import acquire_write_lock
from app.database.repositories.chat_repo import ChatRepository
from app.database.repositories.chat_worktree_repo import ChatWorktreeRepository
from app.platform_utils import get_session_factory

from .types import SessionWorktreeError, SessionWorktreeFailure


@contextlib.asynccontextmanager
async def _writing() -> AsyncIterator[AsyncSession]:
    async with get_session_factory()() as db:
        await acquire_write_lock(db)
        yield db
        await db.commit()


async def list_records(chat_id: str) -> list[ChatWorktreeDTO]:
    async with get_session_factory()() as db:
        return await ChatWorktreeRepository.list_for_chat(db, chat_id)


async def find_record(chat_id: str, worktree_id: str) -> ChatWorktreeDTO | None:
    async with get_session_factory()() as db:
        return await ChatWorktreeRepository.get(db, chat_id, worktree_id)


async def require_record(chat_id: str, worktree_id: str) -> ChatWorktreeDTO:
    record = await find_record(chat_id, worktree_id)
    if record is None:
        raise SessionWorktreeError(SessionWorktreeFailure.NOT_FOUND)
    return record


def require_directory(record: ChatWorktreeDTO) -> str:
    """The copy's directory; a copy whose directory is gone cannot be read or delivered, only removed."""
    if not os.path.isdir(record.path):
        raise SessionWorktreeError(SessionWorktreeFailure.DIRECTORY_MISSING)
    return record.path


async def orphaned_chat_ids() -> list[str]:
    async with get_session_factory()() as db:
        return await ChatWorktreeRepository.orphaned_chat_ids(db)


async def add_record(record: ChatWorktreeDTO) -> None:
    async with _writing() as db:
        await ChatWorktreeRepository.add(db, record)


async def delete_record(worktree_id: str) -> None:
    async with _writing() as db:
        await ChatWorktreeRepository.delete(db, worktree_id)


async def repoint_chat(chat_id: str, edit: Callable[[ChatDTO], dict[str, object]], *, drop_record: str | None = None) -> None:
    """Apply ``edit`` to the chat as it is stored now (it returns the column updates) and drop the ``drop_record`` copy, in
    one transaction. A chat that no longer exists is left alone."""
    async with _writing() as db:
        chat = await ChatRepository.get_chat_by_id(db, chat_id, load_messages=False)
        if chat is not None:
            await ChatRepository.update_chat_fields(db, chat_id, edit(chat))
        if drop_record is not None:
            await ChatWorktreeRepository.delete(db, drop_record)
