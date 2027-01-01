"""Each disposal step on its own: it reports or swallows its own failures and never blocks the steps after it."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import aiosqlite
import pytest
import pytest_asyncio
from langgraph.checkpoint.base import BaseCheckpointSaver
from myrm_agent_harness.agent.security.approval_flow import AllowlistEntry, get_allowlist
from myrm_agent_harness.core.paths import PERSISTENT_ROOT_ENV
from myrm_agent_harness.runtime.context.context_branches import append_context_branch, list_context_branches
from myrm_agent_harness.runtime.context.file_access_tracker import get_file_access_tracker, reset_tracker
from myrm_agent_harness.runtime.context.session.session_context_pins import read_pinned_files, write_pinned_files
from myrm_agent_harness.runtime.paths.execution_paths import ensure_context_dir_exists
from myrm_agent_harness.toolkits.memory.ephemeral_delta.delta_store import EphemeralDeltaStore
from myrm_agent_harness.toolkits.memory.ephemeral_delta.models import EphemeralDeltaItem
from myrm_agent_harness.toolkits.memory.ephemeral_delta.sqlite_persistence import EphemeralDeltaSqlitePersistence

from app.platform_utils import _reset_checkpointer_for_testing
from app.services.agent.adaptive_wakeup import get_adaptive_wakeup_service
from app.services.agent.params.workspace_resolve import chat_session_id
from app.services.chat import chat_disposal
from app.services.infra import kept_sandboxes
from tests.services.chat.disposal_support import (
    APPROVAL_KEY,
    CHAT_ID,
    OWNER,
    Spies,
    grant_and_checkpoint,
    install_spies,
    installed_checkpointer,
    is_granted,
    is_stored,
    point_event_log_at_scratch,
    write_event_log,
)
from tests.support.live_background_jobs import live_background_jobs


@pytest.fixture
def spies(monkeypatch: pytest.MonkeyPatch) -> Spies:
    return install_spies(monkeypatch)


@pytest.fixture(autouse=True)
def event_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return point_event_log_at_scratch(tmp_path, monkeypatch)


@pytest_asyncio.fixture
async def checkpointer() -> AsyncIterator[BaseCheckpointSaver[str]]:
    async with installed_checkpointer() as saver:
        yield saver


@pytest.mark.asyncio
async def test_clear_conversation_state_reports_an_incomplete_checkpoint_clear_yet_drops_the_grants(
    checkpointer: BaseCheckpointSaver[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await grant_and_checkpoint(checkpointer)
    delete_thread = checkpointer.adelete_thread

    async def flaky_delete_thread(thread_id: str) -> None:
        if thread_id == f"chat_{CHAT_ID}":
            raise OSError("disk I/O error")
        await delete_thread(thread_id)

    monkeypatch.setattr(checkpointer, "adelete_thread", flaky_delete_thread)

    assert await chat_disposal.clear_conversation_state(CHAT_ID) is False
    assert not is_granted()


@pytest.mark.asyncio
async def test_a_failing_grant_clear_does_not_change_what_clear_conversation_state_reports(
    checkpointer: BaseCheckpointSaver[str],
) -> None:
    await grant_and_checkpoint(checkpointer)
    unavailable = AsyncMock(side_effect=RuntimeError("allowlist is unavailable"))

    with patch.object(get_allowlist(), "clear_session", unavailable):
        assert await chat_disposal.clear_conversation_state(CHAT_ID) is True

    unavailable.assert_awaited_once_with(OWNER, APPROVAL_KEY)


@pytest.mark.asyncio
async def test_clear_conversation_state_without_a_checkpointer_is_not_an_error() -> None:
    _reset_checkpointer_for_testing()
    await get_allowlist().add(OWNER, AllowlistEntry(permission="shell_exec", tool_name="bash", session_id=APPROVAL_KEY))

    assert await chat_disposal.clear_conversation_state(CHAT_ID) is False
    assert not is_granted()


@pytest.mark.asyncio
async def test_clear_conversation_state_is_idempotent(checkpointer: BaseCheckpointSaver[str]) -> None:
    await grant_and_checkpoint(checkpointer)

    assert await chat_disposal.clear_conversation_state(CHAT_ID) is True
    assert await chat_disposal.clear_conversation_state(CHAT_ID) is True


@pytest.mark.asyncio
async def test_remove_chat_files_cleans_every_workspace_in_one_batch(spies: Spies) -> None:
    await chat_disposal.remove_chat_files(["a", "b", "c"])

    spies.workspace.assert_awaited_once_with(["a", "b", "c"])


@pytest.mark.asyncio
async def test_remove_chat_files_swallows_a_failing_workspace_cleanup(spies: Spies) -> None:
    spies.workspace.side_effect = RuntimeError("vault scan unavailable")

    await chat_disposal.remove_chat_files([CHAT_ID])

    spies.workspace.assert_awaited_once_with([CHAT_ID])


@pytest.mark.asyncio
async def test_remove_chat_files_removes_the_context_directory_of_every_chat(spies: Spies) -> None:
    await chat_disposal.remove_chat_files(["a", "b", "c"])

    assert [call.args[0] for call in spies.context.await_args_list] == ["a", "b", "c"]


@pytest.mark.asyncio
async def test_a_failing_context_removal_does_not_stop_the_next_chat_or_the_workspace_cleanup(spies: Spies) -> None:
    spies.context.side_effect = [OSError("directory is busy"), None]

    await chat_disposal.remove_chat_files(["a", "b"])

    assert [call.args[0] for call in spies.context.await_args_list] == ["a", "b"]
    spies.workspace.assert_awaited_once_with(["a", "b"])


@pytest.mark.asyncio
async def test_a_failing_workspace_cleanup_does_not_stop_the_context_removal(spies: Spies) -> None:
    spies.workspace.side_effect = RuntimeError("vault scan unavailable")

    await chat_disposal.remove_chat_files([CHAT_ID])

    spies.context.assert_awaited_once_with(CHAT_ID)


@pytest.mark.asyncio
async def test_an_unreadable_kept_sandbox_registry_does_not_stop_the_workspace_or_context_cleanup(
    spies: Spies,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(kept_sandboxes, "kept_names", MagicMock(side_effect=OSError("registry is unreadable")))

    await chat_disposal.remove_chat_files([CHAT_ID])

    spies.workspace.assert_awaited_once_with([CHAT_ID])
    spies.context.assert_awaited_once_with(CHAT_ID)


@pytest.mark.asyncio
async def test_remove_chat_files_erases_what_a_chat_wrote_into_the_context_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Branch bookmarks, pins and snapshot access records live outside the chat workspace, so only this step reaches them."""
    monkeypatch.setenv(PERSISTENT_ROOT_ENV, str(tmp_path))
    monkeypatch.setattr("app.services.infra.sandbox_cleanup.cleanup_chat_workspaces", AsyncMock(return_value={}))
    await reset_tracker()
    tracker = await get_file_access_tracker()
    snapshot = ".context/{chat}/snapshots/1700000000_ab12cd34.jsonl.gz"
    try:
        for chat_id in (CHAT_ID, "another-chat"):
            ensure_context_dir_exists(chat_id, "snapshots")
            write_pinned_files(chat_id, ["notes.md"])
            append_context_branch(chat_id, snapshot_path=snapshot.format(chat=chat_id), label="bookmark")
            await tracker.record_access(str(tmp_path / snapshot.format(chat=chat_id)), chat_id)
        assert (tmp_path / ".context" / CHAT_ID / "branches.json").is_file()
        assert len(await tracker.get_session_files(CHAT_ID)) == 1

        await chat_disposal.remove_chat_files([CHAT_ID])

        assert not (tmp_path / ".context" / CHAT_ID).exists()
        assert await tracker.get_session_files(CHAT_ID) == []
        assert read_pinned_files("another-chat") == ["notes.md"]
        assert len(list_context_branches("another-chat")) == 1
        assert len(await tracker.get_session_files("another-chat")) == 1
    finally:
        await reset_tracker()


@pytest.mark.asyncio
async def test_remove_chat_worktrees_cleans_every_chat_in_one_batch(spies: Spies) -> None:
    await chat_disposal.remove_chat_worktrees(["a", "b", "c"])

    spies.worktrees.assert_awaited_once_with(["a", "b", "c"])


@pytest.mark.asyncio
async def test_remove_chat_worktrees_swallows_a_failing_cleanup(spies: Spies) -> None:
    spies.worktrees.side_effect = RuntimeError("git is not installed")

    await chat_disposal.remove_chat_worktrees([CHAT_ID])

    spies.worktrees.assert_awaited_once_with([CHAT_ID])


@pytest.mark.asyncio
async def test_a_failing_worktree_cleanup_does_not_stop_the_file_cleanup(spies: Spies) -> None:
    spies.worktrees.side_effect = RuntimeError("git is not installed")

    await chat_disposal.dispose_permanently_deleted_chats([CHAT_ID])

    spies.worktrees.assert_awaited_once_with([CHAT_ID])
    spies.workspace.assert_awaited_once_with([CHAT_ID])


@pytest.mark.asyncio
async def test_forget_chat_memories_survives_a_failing_vector_store(spies: Spies) -> None:
    spies.memory_purge.side_effect = RuntimeError("vector store unavailable")

    await chat_disposal.forget_chat_memories(CHAT_ID)

    spies.retry_queue.assert_awaited_once_with(CHAT_ID)


@pytest.mark.asyncio
async def test_a_failing_step_does_not_stop_the_remaining_disposal_steps(
    checkpointer: BaseCheckpointSaver[str],
    spies: Spies,
) -> None:
    spies.memory_purge.side_effect = RuntimeError("vector store unavailable")
    spies.ephemeral_delta.side_effect = RuntimeError("cache corrupted")
    await grant_and_checkpoint(checkpointer)

    await chat_disposal.dispose_permanently_deleted_chats([CHAT_ID])

    assert not await is_stored(checkpointer, CHAT_ID)
    assert not is_granted()
    spies.workspace.assert_awaited_once_with([CHAT_ID])


@pytest.mark.asyncio
async def test_remove_chat_event_log_deletes_only_that_chats_file(event_logs: Path) -> None:
    own_log = write_event_log(event_logs, CHAT_ID)
    other_log = write_event_log(event_logs, "another-chat")

    await chat_disposal.remove_chat_event_log(CHAT_ID)
    await chat_disposal.remove_chat_event_log(CHAT_ID)  # a chat that never logged is not an error

    assert not own_log.exists()
    assert other_log.exists()


@pytest.mark.asyncio
async def test_remove_chat_event_log_never_touches_files_outside_the_log_directory(event_logs: Path) -> None:
    outside = write_event_log(event_logs.parent, "outside")

    await chat_disposal.remove_chat_event_log("../outside")

    assert outside.exists()


@pytest.mark.asyncio
async def test_a_failing_event_log_removal_does_not_stop_the_remaining_disposal_steps(
    checkpointer: BaseCheckpointSaver[str],
    spies: Spies,
    event_logs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_event_log(event_logs, CHAT_ID)
    monkeypatch.setattr(
        "myrm_agent_harness.agent.event_log.backends.file_backend.FileEventLogBackend.remove_session_log",
        AsyncMock(side_effect=PermissionError("log directory is read-only")),
    )
    await grant_and_checkpoint(checkpointer)

    await chat_disposal.dispose_permanently_deleted_chats([CHAT_ID])

    assert not await is_stored(checkpointer, CHAT_ID)
    assert not is_granted()
    spies.memory_purge.assert_awaited_once_with(CHAT_ID)
    spies.workspace.assert_awaited_once_with([CHAT_ID])


@pytest.mark.asyncio
async def test_clear_runtime_caches_forgets_the_wake_budget_and_stop_flag_of_the_chat(spies: Spies) -> None:
    service = get_adaptive_wakeup_service()
    service.record_user_stop(CHAT_ID)

    await chat_disposal.clear_runtime_caches(CHAT_ID)

    spies.runtime_pool.assert_awaited_once_with(CHAT_ID)
    assert not service.get_budget_state(CHAT_ID).is_user_stopped


@pytest.mark.asyncio
async def test_clear_runtime_caches_ends_the_background_jobs_of_the_chat_and_only_those(spies: Spies) -> None:
    async with live_background_jobs() as jobs:
        own = await jobs.start(APPROVAL_KEY)
        other = await jobs.start(chat_session_id("another-chat"))

        await chat_disposal.clear_runtime_caches(CHAT_ID)

        assert not own.is_running
        assert own.status == "killed"
        assert other.is_running


@pytest.mark.asyncio
async def test_clearing_a_chat_whose_id_looks_like_a_session_key_ends_only_its_own_jobs(spies: Spies) -> None:
    """The jobs of chat "chat_a" are keyed ``chat_chat_a``; the key ``chat_a`` is chat "a"'s, whose id this one is not."""
    async with live_background_jobs() as jobs:
        own = await jobs.start(chat_session_id("chat_a"))
        lookalike = await jobs.start(chat_session_id("a"))

        await chat_disposal.clear_runtime_caches("chat_a")

        assert own.status == "killed"
        assert lookalike.is_running


@pytest.mark.asyncio
async def test_a_failing_job_registry_does_not_stop_the_remaining_runtime_steps(spies: Spies) -> None:
    service = get_adaptive_wakeup_service()
    service.record_user_stop(CHAT_ID)
    registry = MagicMock(kill_session_jobs=AsyncMock(side_effect=RuntimeError("registry is unavailable")))

    with patch("myrm_agent_harness.api.hooks.get_background_registry", return_value=registry):
        await chat_disposal.clear_runtime_caches(CHAT_ID)

    registry.kill_session_jobs.assert_awaited_once_with(APPROVAL_KEY)
    spies.execution_cache.assert_awaited_once_with(CHAT_ID)
    assert not service.get_budget_state(CHAT_ID).is_user_stopped


@pytest.mark.asyncio
async def test_clear_conversation_state_keeps_the_background_jobs_of_the_chat(
    checkpointer: BaseCheckpointSaver[str],
) -> None:
    """Focus & Flush starts the conversation over; the dev server the chat started keeps serving."""
    async with live_background_jobs() as jobs:
        job = await jobs.start(APPROVAL_KEY)

        await chat_disposal.clear_conversation_state(CHAT_ID)

        assert job.is_running


@pytest.mark.asyncio
async def test_clear_runtime_caches_leaves_the_loop_running_while_the_delta_store_waits_for_its_lock(
    tmp_path: Path,
    spies: Spies,
) -> None:
    """A coroutine holding the write lock can only release it when the loop runs, so a clear that waits for the lock on
    the loop thread is refused once its timeout is over."""
    db_path = tmp_path / "memory.db"
    persistence = EphemeralDeltaSqlitePersistence(db_path)
    store = EphemeralDeltaStore(persistence=persistence)
    store.record_delta(CHAT_ID, EphemeralDeltaItem(delta_id="delta-1", target_key="name", content="Ada"))
    spies.ephemeral_delta.side_effect = store.clear

    async with aiosqlite.connect(db_path) as writer:
        await writer.execute("BEGIN IMMEDIATE")

        async def release_the_lock() -> None:
            await asyncio.sleep(0.3)
            await writer.commit()

        release = asyncio.create_task(release_the_lock())
        await chat_disposal.clear_runtime_caches(CHAT_ID)
        await release

    assert persistence.load_raw_deltas(CHAT_ID) == []
