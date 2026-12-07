"""Unit tests for DBAllowlistStore database persistence with agent_id scope."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone, tzinfo

import pytest
from myrm_agent_harness.agent.security.approval_flow import AllowlistEntry

from app.database.allowlist_store import DBAllowlistStore
from app.database.connection import init_database
from app.platform_utils import get_session_factory
from tests.support.allowlist_test_seed import clear_allowlist_entries
from tests.support.host_clock import pin_host_clock_to_utc_plus_8


@pytest.fixture(autouse=True)
def _setup_db():
    asyncio.run(init_database())
    asyncio.run(clear_allowlist_entries())
    yield
    asyncio.run(clear_allowlist_entries())


@pytest.fixture(autouse=True)
def _host_clock_at_utc_plus_8() -> Iterator[None]:
    """Run every test here with the process clock at UTC+8, so an expiry read as the host's local time is eight hours off."""
    with pin_host_clock_to_utc_plus_8():
        yield


def _stand_at(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    """Make the store's clock answer ``instant``, so a test can stand exactly on an expiry."""

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return instant.astimezone(tz)

    monkeypatch.setattr("app.database.allowlist_store.datetime", FrozenDatetime)


class TestDBAllowlistStore:
    @pytest.mark.asyncio
    async def test_save_and_load_with_agent_scope(self):
        factory = get_session_factory()
        store = DBAllowlistStore(factory)
        user_id = "sandbox"

        entry = AllowlistEntry(
            permission="mcp_invoke",
            tool_name="mcp__github__create_issue",
            tool_args_hash=None,
            command_pattern=None,
            agent_id="code_assistant_subagent",
        )

        await store.save(user_id, entry)

        entries = await store.load(user_id)
        assert len(entries) == 1
        loaded = entries[0]
        assert loaded.permission == "mcp_invoke"
        assert loaded.tool_name == "mcp__github__create_issue"
        assert loaded.agent_id == "code_assistant_subagent"

    @pytest.mark.asyncio
    async def test_remove_with_agent_scope(self):
        factory = get_session_factory()
        store = DBAllowlistStore(factory)
        user_id = "sandbox"

        entry_a = AllowlistEntry(
            permission="mcp_invoke",
            tool_name="mcp__github__create_issue",
            agent_id="agent_a",
        )
        entry_b = AllowlistEntry(
            permission="mcp_invoke",
            tool_name="mcp__github__create_issue",
            agent_id="agent_b",
        )

        await store.save(user_id, entry_a)
        await store.save(user_id, entry_b)

        entries = await store.load(user_id)
        assert len(entries) == 2

        # Remove only agent_a
        await store.remove(
            user_id,
            permission="mcp_invoke",
            tool_name="mcp__github__create_issue",
            agent_id="agent_a",
        )

        remaining = await store.load(user_id)
        assert len(remaining) == 1
        assert remaining[0].agent_id == "agent_b"

    @pytest.mark.asyncio
    async def test_removing_an_entry_that_was_never_saved_leaves_the_others_alone(self):
        store = DBAllowlistStore(get_session_factory())
        await store.save(
            "sandbox",
            AllowlistEntry(permission="mcp_invoke", tool_name="mcp__github__create_issue", agent_id="agent_a"),
        )

        await store.remove(
            "sandbox",
            permission="mcp_invoke",
            tool_name="mcp__github__create_issue",
            agent_id="agent_b",
        )

        remaining = await store.load("sandbox")
        assert [(entry.tool_name, entry.agent_id) for entry in remaining] == [("mcp__github__create_issue", "agent_a")]

    @pytest.mark.asyncio
    async def test_save_and_load_with_expires_at(self):

        await clear_allowlist_entries()
        factory = get_session_factory()
        store = DBAllowlistStore(factory)
        user_id = "sandbox"
        future_ts = time.time() + 3600.0

        entry = AllowlistEntry(
            permission="shell_exec",
            tool_name="bash",
            expires_at=future_ts,
        )

        await store.save(user_id, entry)

        entries = await store.load(user_id)
        assert len(entries) == 1
        assert entries[0].expires_at is not None
        assert abs(entries[0].expires_at - future_ts) < 2.0

    @pytest.mark.asyncio
    async def test_expired_entry_auto_cleanup(self):
        factory = get_session_factory()
        store = DBAllowlistStore(factory)
        user_id = "sandbox"
        past_ts = time.time() - 3600.0

        entry = AllowlistEntry(
            permission="shell_exec",
            tool_name="bash",
            expires_at=past_ts,
        )

        await store.save(user_id, entry)

        entries = await store.load(user_id)
        assert len(entries) == 0

    @pytest.mark.asyncio
    async def test_loaded_entry_carries_the_instant_it_was_written(self):
        store = DBAllowlistStore(get_session_factory())
        before = time.time()
        await store.save("sandbox", AllowlistEntry(permission="shell_exec", tool_name="bash"))
        after = time.time()

        (entry,) = await store.load("sandbox")

        # The database stamps whole seconds, so the stamp may sit up to a second before the write.
        assert before - 1.0 <= entry.created_at <= after

    @pytest.mark.asyncio
    async def test_entry_that_expires_at_this_very_instant_is_not_granted(self, monkeypatch: pytest.MonkeyPatch):
        """The prune keeps a row that expires exactly now; the load must still not hand it out."""
        expires_at = datetime(2026, 12, 7, 5, 0, 0, tzinfo=timezone.utc)
        store = DBAllowlistStore(get_session_factory())
        await store.save("sandbox", AllowlistEntry(permission="shell_exec", tool_name="bash", expires_at=expires_at.timestamp()))

        _stand_at(monkeypatch, expires_at)
        assert await store.load("sandbox") == []

        _stand_at(monkeypatch, expires_at - timedelta(seconds=1))
        granted = await store.load("sandbox")
        assert [entry.tool_name for entry in granted] == ["bash"]
        assert granted[0].expires_at == expires_at.timestamp()

    @pytest.mark.asyncio
    async def test_update_expires_at_on_duplicate_save(self):
        factory = get_session_factory()
        store = DBAllowlistStore(factory)
        user_id = "sandbox"
        t1 = time.time() + 1000.0
        t2 = time.time() + 3600.0

        entry1 = AllowlistEntry(
            permission="shell_exec",
            tool_name="bash",
            expires_at=t1,
        )
        await store.save(user_id, entry1)

        entry2 = AllowlistEntry(
            permission="shell_exec",
            tool_name="bash",
            expires_at=t2,
        )
        await store.save(user_id, entry2)

        entries = await store.load(user_id)
        assert len(entries) == 1
        assert entries[0].expires_at is not None
        assert abs(entries[0].expires_at - t2) < 2.0

    @pytest.mark.asyncio
    async def test_session_scoped_entry_skipped_from_db_persistence(self):
        """Ensure that entries with session_id set are never written to database."""
        factory = get_session_factory()
        store = DBAllowlistStore(factory)
        user_id = "sandbox"

        session_entry = AllowlistEntry(
            permission="shell_exec",
            tool_name="bash",
            session_id="session_do_not_persist_123",
        )
        await store.save(user_id, session_entry)

        entries = await store.load(user_id)
        assert len(entries) == 0
