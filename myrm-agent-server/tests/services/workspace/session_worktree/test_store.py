"""The copies a chat holds, as the database keeps them, and the chat row that points into them.

[INPUT]
- app.services.workspace.session_worktree.store (POS: the only module of the service that touches the database)

[OUTPUT]
- Coverage that a copy is found only through its own chat, that a chat's folders and the removal of a copy's record
  change together, that a chat that is gone is skipped without losing the record's removal, and which chats are orphans

[POS]
The chat's folders and the list of its copies must never disagree: a chat that points into a copy nobody recorded leaves a
directory nothing cleans up.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.database.dto import ChatDTO
from app.services.workspace.session_worktree import store
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure
from tests.support.session_worktree_kit import ChatFactory, read_chat
from tests.support.session_worktree_kit import copy_record as _record

pytestmark = pytest.mark.usefixtures("stored")


async def test_a_stored_copy_is_listed_and_found_through_its_chat(make_chat: ChatFactory) -> None:
    chat_id = await make_chat()
    record = _record(chat_id)

    await store.add_record(record)

    assert [item.id for item in await store.list_records(chat_id)] == [record.id]
    found = await store.find_record(chat_id, record.id)
    assert found is not None and found.path == record.path
    assert (await store.require_record(chat_id, record.id)).id == record.id


async def test_a_copy_is_not_found_through_another_chat(make_chat: ChatFactory) -> None:
    record = _record(await make_chat())
    await store.add_record(record)
    other = await make_chat()

    assert await store.find_record(other, record.id) is None
    with pytest.raises(SessionWorktreeError) as refused:
        await store.require_record(other, record.id)
    assert refused.value.reason is SessionWorktreeFailure.NOT_FOUND


async def test_a_chat_holds_one_copy_per_repository(make_chat: ChatFactory) -> None:
    chat_id = await make_chat()
    await store.add_record(_record(chat_id))

    with pytest.raises(Exception, match="(?i)unique|constraint"):
        await store.add_record(_record(chat_id, path="/host/other"))


async def test_deleting_a_record_leaves_the_others(make_chat: ChatFactory) -> None:
    chat_id = await make_chat()
    first = _record(chat_id, source_root="/work/a")
    second = _record(chat_id, source_root="/work/b")
    await store.add_record(first)
    await store.add_record(second)

    await store.delete_record(first.id)

    assert [item.id for item in await store.list_records(chat_id)] == [second.id]


async def test_a_copy_whose_directory_is_gone_cannot_be_read(tmp_path: Path, make_chat: ChatFactory) -> None:
    record = _record(await make_chat(), path=str(tmp_path / "missing"))

    with pytest.raises(SessionWorktreeError) as refused:
        store.require_directory(record)
    assert refused.value.reason is SessionWorktreeFailure.DIRECTORY_MISSING

    (tmp_path / "missing").mkdir()
    assert store.require_directory(record) == str(tmp_path / "missing")


async def test_the_chat_row_is_changed_and_the_record_dropped_together(make_chat: ChatFactory) -> None:
    chat_id = await make_chat(workspace="/work/app")
    record = _record(chat_id)
    await store.add_record(record)

    await store.repoint_chat(chat_id, lambda chat: {"workspace_dir": "/host/copy"}, drop_record=record.id)

    assert (await read_chat(chat_id)).workspace_dir == "/host/copy"
    assert await store.list_records(chat_id) == []


async def test_the_edit_sees_the_chat_as_it_is_stored_now(make_chat: ChatFactory) -> None:
    chat_id = await make_chat(workspace="/work/app", roots=[("/work/extra", True)])
    seen: list[ChatDTO] = []

    def edit(chat: ChatDTO) -> dict[str, object]:
        seen.append(chat)
        return {}

    await store.repoint_chat(chat_id, edit)

    assert seen[0].workspace_dir == "/work/app"
    assert [root["path"] for root in seen[0].session_access_roots or []] == ["/work/extra"]


async def test_a_chat_that_is_gone_is_skipped_but_the_record_is_still_dropped() -> None:
    chat_id = str(uuid.uuid4())
    record = _record(chat_id)
    await store.add_record(record)

    def edit(chat: ChatDTO) -> dict[str, object]:
        raise AssertionError("there is no chat to edit")

    await store.repoint_chat(chat_id, edit, drop_record=record.id)

    assert await store.list_records(chat_id) == []


async def test_an_edit_that_fails_changes_neither_the_chat_nor_the_records(make_chat: ChatFactory) -> None:
    chat_id = await make_chat(workspace="/work/app")
    record = _record(chat_id)
    await store.add_record(record)

    def edit(chat: ChatDTO) -> dict[str, object]:
        raise RuntimeError("cannot edit")

    with pytest.raises(RuntimeError):
        await store.repoint_chat(chat_id, edit, drop_record=record.id)

    assert (await read_chat(chat_id)).workspace_dir == "/work/app"
    assert [item.id for item in await store.list_records(chat_id)] == [record.id]


async def test_only_chats_that_are_gone_are_orphans(make_chat: ChatFactory) -> None:
    alive = await make_chat()
    gone = str(uuid.uuid4())
    await store.add_record(_record(alive))
    await store.add_record(_record(gone))

    assert await store.orphaned_chat_ids() == [gone]
