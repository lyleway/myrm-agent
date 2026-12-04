"""The messages of a fork: which of the parent's messages are copied and how, how the fork is titled, and what the acceptance
audit prompt says and where it sits."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Message
from tests.services.chat.fork_support import fork, isolate_fork, make_parent, messages_of, title_of

_TITLE_LIMIT = 255
_SNIPPET_LIMIT = 40
_ACCEPTANCE = "acceptance_verifier"


@pytest.fixture(autouse=True)
def _isolated_fork(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    isolate_fork(tmp_path, monkeypatch)


@pytest.mark.asyncio
class TestCopy:
    async def test_messages_are_copied_with_their_fields_under_new_ids(self, db_session: AsyncSession) -> None:
        parent_id = await make_parent(db_session, ["question", "answer"])
        await db_session.execute(
            update(Message)
            .where(Message.chat_id == parent_id, Message.content == "answer")
            .values(role="assistant", extra_data={"model": "m1"}, sibling_group_id="group-1")
        )
        await db_session.commit()

        child_id = await fork(db_session, parent_id, 1)

        originals, copies = await messages_of(db_session, parent_id), await messages_of(db_session, child_id)
        assert [(m.role, m.content, m.extra_data, m.sent_timezone) for m in copies] == [
            (m.role, m.content, m.extra_data, m.sent_timezone) for m in originals
        ]
        assert [m.created_at for m in copies] == [m.created_at for m in originals]
        assert {m.id for m in copies}.isdisjoint({m.id for m in originals})
        assert [m.sibling_group_id for m in copies] == [None, None]
        assert all(m.is_active for m in copies)

    async def test_hidden_messages_neither_count_nor_give_the_title(self, db_session: AsyncSession) -> None:
        parent_id = await make_parent(db_session, ["first", "hidden", "third"])
        await db_session.execute(
            update(Message).where(Message.chat_id == parent_id, Message.content == "hidden").values(is_active=False)
        )
        await db_session.commit()

        child_id = await fork(db_session, parent_id, 1)

        assert [m.content for m in await messages_of(db_session, child_id)] == ["first", "third"]
        assert await title_of(db_session, child_id) == "Branch: third"


@pytest.mark.asyncio
class TestTitle:
    async def test_the_title_comes_from_the_message_the_fork_starts_at(self, db_session: AsyncSession) -> None:
        parent_id = await make_parent(db_session, ["first", "  Plan the migration  ", "third"])

        child_id = await fork(db_session, parent_id, 1)

        assert await title_of(db_session, child_id) == "Branch: Plan the migration"

    @pytest.mark.parametrize(
        ("content", "snippet"),
        [
            ("x" * (_SNIPPET_LIMIT + 10), "x" * _SNIPPET_LIMIT + "..."),
            ("y" * _SNIPPET_LIMIT, "y" * _SNIPPET_LIMIT),
            ("a" * (_SNIPPET_LIMIT - 1) + " " + "b" * 10, "a" * (_SNIPPET_LIMIT - 1) + "..."),
        ],
        ids=["longer is cut and marked", "exact fit is not marked", "cut snippet is trimmed before the mark"],
    )
    async def test_the_snippet_is_cut_at_the_limit(self, db_session: AsyncSession, content: str, snippet: str) -> None:
        parent_id = await make_parent(db_session, [content])

        child_id = await fork(db_session, parent_id, 0)

        assert await title_of(db_session, child_id) == f"Branch: {snippet}"

    @pytest.mark.parametrize(
        ("parent_title", "expected"), [("Research Chat", "Research Chat"), ("", "Conversation"), (None, "Conversation")]
    )
    async def test_an_empty_message_falls_back_to_the_parent_title(
        self, db_session: AsyncSession, parent_title: str | None, expected: str
    ) -> None:
        parent_id = await make_parent(db_session, [""], title=parent_title)

        child_id = await fork(db_session, parent_id, 0)

        assert await title_of(db_session, child_id) == f"Branch from: {expected}"

    async def test_a_title_the_caller_gives_is_trimmed_and_capped(self, db_session: AsyncSession) -> None:
        parent_id = await make_parent(db_session, ["hello"])

        capped = await fork(db_session, parent_id, 0, new_title="  " + "t" * 300 + "  ")
        trimmed = await fork(db_session, parent_id, 0, new_title="  Mine  ")

        assert await title_of(db_session, capped) == "t" * _TITLE_LIMIT
        assert await title_of(db_session, trimmed) == "Mine"

    @pytest.mark.parametrize(("parent_title", "expected"), [("Research Chat", "Research Chat"), ("", "Task"), (None, "Task")])
    async def test_an_acceptance_fork_is_titled_after_the_parent(
        self, db_session: AsyncSession, parent_title: str | None, expected: str
    ) -> None:
        parent_id = await make_parent(db_session, ["hello"], title=parent_title)

        child_id = await fork(db_session, parent_id, 0, fork_mode=_ACCEPTANCE)

        assert await title_of(db_session, child_id) == f"[Audit] Acceptance: {expected}"

    async def test_a_title_the_caller_gives_wins_over_the_acceptance_title(self, db_session: AsyncSession) -> None:
        parent_id = await make_parent(db_session, ["hello"])

        child_id = await fork(db_session, parent_id, 0, fork_mode=_ACCEPTANCE, new_title="Mine")

        assert await title_of(db_session, child_id) == "Mine"


@pytest.mark.asyncio
class TestAuditPrompt:
    async def test_a_plain_fork_adds_no_prompt(self, db_session: AsyncSession) -> None:
        parent_id = await make_parent(db_session, ["one", "two"])

        child_id = await fork(db_session, parent_id, 1)

        assert [message.content for message in await messages_of(db_session, child_id)] == ["one", "two"]

    async def test_the_prompt_comes_after_the_copies_and_is_flagged(self, db_session: AsyncSession) -> None:
        parent_id = await make_parent(db_session, ["one", "two", "three"])

        child_id = await fork(db_session, parent_id, 1, fork_mode=_ACCEPTANCE)

        rows = await messages_of(db_session, child_id)
        copies, prompt = rows[:-1], rows[-1]
        assert [message.content for message in copies] == ["one", "two"]
        assert prompt.role == "user"
        assert prompt.sent_timezone == "UTC"
        assert prompt.extra_data == {"is_acceptance_audit_prompt": True}
        assert prompt.content.startswith("[INDEPENDENT ACCEPTANCE AUDIT INITIATED]")
        assert prompt.created_at == copies[-1].created_at + timedelta(milliseconds=10)

    async def test_the_scope_is_part_of_the_prompt_only_when_given(self, db_session: AsyncSession) -> None:
        parent_id = await make_parent(db_session, ["one"])

        scoped = await fork(db_session, parent_id, 0, fork_mode=_ACCEPTANCE, acceptance_scope="payments only")
        unscoped = await fork(db_session, parent_id, 0, fork_mode=_ACCEPTANCE)

        scoped_prompt = (await messages_of(db_session, scoped))[-1].content
        unscoped_prompt = (await messages_of(db_session, unscoped))[-1].content
        assert scoped_prompt.endswith("with exact evidence.\nSpecific Audit Scope: payments only")
        assert "Specific Audit Scope" not in unscoped_prompt
