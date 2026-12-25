"""What a paired phone sees and may decide under its chat: the permission requests of external agents, and nothing else.

The mobile gate binds ``/api/v1/chats/{chat_id}/…`` to the chat of the pair token, so these routes are the only way a
session token reaches an approval. The global ``/approvals`` routes are not open to it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from myrm_agent_harness.toolkits.acp.types import PermissionVerdict
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database.models.approval import ApprovalRecord
from app.database.models.base import Base
from app.services.approvals.external_agent_permission import ACTION_TYPE, pending_permission_answers
from app.services.approvals.registry import ApprovalRegistry
from app.services.event.app_event_bus import AppEventType
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="chats")

Waiting = Callable[[str], "asyncio.Future[PermissionVerdict]"]


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'approvals.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture(autouse=True)
def _registry_on_test_db(session_factory: async_sessionmaker[AsyncSession]) -> Iterator[None]:
    @asynccontextmanager
    async def get_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    with patch("app.services.approvals.registry.get_session", get_session):
        yield


@pytest.fixture
def bus() -> Iterator[MagicMock]:
    bus = MagicMock()
    with patch("app.services.approvals.registry.get_event_bus", return_value=bus):
        yield bus


@pytest.fixture
def waiting() -> Iterator[Waiting]:
    """The turn that asked: a future the decision on a request resolves, forgotten at the end of the test."""
    expected: list[str] = []

    def expect(approval_id: str) -> asyncio.Future[PermissionVerdict]:
        expected.append(approval_id)
        return pending_permission_answers.expect(approval_id)

    yield expect
    for approval_id in expected:
        pending_permission_answers.forget(approval_id)


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:
        yield http


async def _seed(
    session_factory: async_sessionmaker[AsyncSession],
    approval_id: str,
    *,
    chat_id: str = "chat-1",
    action_type: str = ACTION_TYPE,
    thread_id: str | None = None,
    status: str = "PENDING",
) -> None:
    async with session_factory() as db:
        db.add(
            ApprovalRecord(
                id=approval_id,
                agent_id="agent-1",
                chat_id=chat_id,
                thread_id=thread_id,
                action_type=action_type,
                reason="claude: Run: ls",
                severity="warning",
                payload={"agent": "claude", "kind": "execute", "command": "ls"},
                status=status,
                created_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
            )
        )
        await db.commit()


async def _status_of(approval_id: str) -> str:
    record = await ApprovalRegistry.get_approval(approval_id)
    assert record is not None
    return record.status


def _list(chat_id: str) -> str:
    return f"/api/v1/chats/{chat_id}/approvals"


def _resolve(chat_id: str, approval_id: str) -> str:
    return f"/api/v1/chats/{chat_id}/approvals/{approval_id}/resolve"


class TestList:
    async def test_the_phone_sees_this_chats_permission_requests_and_how_many_more_wait_for_the_computer(
        self, client: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        await _seed(session_factory, "asks")
        await _seed(session_factory, "other-chat", chat_id="chat-2")
        await _seed(session_factory, "decided", status="APPROVED")
        await _seed(session_factory, "shell", action_type="shell_command", thread_id="thread-1")
        await _seed(session_factory, "second-shell", action_type="shell_command", thread_id="thread-2")

        response = await client.get(_list("chat-1"))

        assert response.status_code == 200
        body = response.json()
        assert [item["id"] for item in body["approvals"]] == ["asks"]
        assert body["approvals"][0]["action_type"] == ACTION_TYPE
        assert body["approvals"][0]["chat_id"] == "chat-1"
        assert body["approvals"][0]["payload"]["command"] == "ls"
        assert body["desktop_only"] == 2

    async def test_a_chat_nothing_waits_on_lists_nothing(self, client: httpx.AsyncClient) -> None:
        response = await client.get(_list("quiet-chat"))

        assert response.status_code == 200
        assert response.json() == {"approvals": [], "desktop_only": 0}


class TestResolve:
    @pytest.mark.parametrize(
        ("decision", "allowed", "status"),
        [("approve", True, "APPROVED"), ("deny", False, "REJECTED"), ("reject", False, "REJECTED")],
    )
    async def test_a_decision_reaches_the_turn_that_asked(
        self,
        client: httpx.AsyncClient,
        session_factory: async_sessionmaker[AsyncSession],
        waiting: Waiting,
        decision: str,
        allowed: bool,
        status: str,
    ) -> None:
        await _seed(session_factory, "asks")
        turn = waiting("asks")

        response = await client.post(_resolve("chat-1", "asks"), json={"decision": decision})

        assert response.status_code == 200
        assert response.json()["status"] == status
        assert (await asyncio.wait_for(turn, timeout=2)).allowed is allowed
        assert await _status_of("asks") == status

    async def test_the_cards_of_it_close_on_every_other_device(
        self, client: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession], bus: MagicMock
    ) -> None:
        await _seed(session_factory, "asks")

        await client.post(_resolve("chat-1", "asks"), json={"decision": "approve"})

        resolved = [
            event.data for (event,), _ in bus.publish.call_args_list if event.event_type == AppEventType.APPROVAL_RESOLVED
        ]
        assert [(data["action"], data["approval_id"]) for data in resolved] == [("decided", "asks")]

    @pytest.mark.parametrize(
        ("chat_id", "approval_id", "action_type", "status"),
        [
            pytest.param("chat-2", "asks", ACTION_TYPE, "PENDING", id="another-chat"),
            pytest.param("chat-1", "asks", "shell_command", "PENDING", id="a-type-a-phone-may-not-decide"),
            pytest.param("chat-1", "missing", ACTION_TYPE, "PENDING", id="unknown-request"),
            pytest.param("chat-1", "asks", ACTION_TYPE, "APPROVED", id="already-decided"),
        ],
    )
    async def test_what_a_phone_may_not_decide_is_not_found_and_stays_as_it_was(
        self,
        client: httpx.AsyncClient,
        session_factory: async_sessionmaker[AsyncSession],
        waiting: Waiting,
        chat_id: str,
        approval_id: str,
        action_type: str,
        status: str,
    ) -> None:
        await _seed(session_factory, "asks", action_type=action_type, status=status)
        turn = waiting("asks")

        response = await client.post(_resolve(chat_id, approval_id), json={"decision": "approve"})

        assert response.status_code == 404
        assert await _status_of("asks") == status
        assert not turn.done()

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param({"decision": "approve", "allow_always": True}, id="a-standing-rule"),
            pytest.param({"decision": "approve", "edited_payload": {"command": "rm -rf /"}}, id="an-edit"),
            pytest.param({"decision": "deny", "comment": "not now"}, id="a-note"),
            pytest.param({"decision": "approve", "ttl_seconds": 3600}, id="a-lifetime"),
            pytest.param({"decision": "maybe"}, id="a-decision-that-is-neither"),
            pytest.param({}, id="no-decision"),
        ],
    )
    async def test_anything_but_the_decision_is_refused_and_decides_nothing(
        self,
        client: httpx.AsyncClient,
        session_factory: async_sessionmaker[AsyncSession],
        waiting: Waiting,
        body: dict[str, object],
    ) -> None:
        await _seed(session_factory, "asks")
        turn = waiting("asks")

        response = await client.post(_resolve("chat-1", "asks"), json=body)

        assert response.status_code == 422
        assert await _status_of("asks") == "PENDING"
        assert not turn.done()
