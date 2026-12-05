"""Integration: mobile hub pair-token lifecycle through E2EE + AuthMiddleware + remote-access + attach.

Critical path (E2EE session, pairing, auth middleware, mobile_gate, gateway session tracking, attach gate)
uses real implementations — no mocks. The phone's pair token travels sealed inside its E2EE session.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.api.agents.general_agent.active_sessions import router as agents_attach_router
from app.api.agents.general_agent.streaming import router as agents_streaming_router
from app.api.remote_access.router import router as remote_access_router
from app.config.deploy_mode import get_deploy_mode
from app.config.settings import settings
from app.database.dto import ChatCreate
from app.middleware.auth import AuthMiddleware
from app.middleware.e2ee import E2EEMiddleware
from app.remote_access.pairing import (
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    create_pairing_token,
    parse_pairing_token,
)
from app.services.agent.gateway import get_agent_gateway
from app.services.agent.streaming_support.stream_collector import ACTIVE_COLLECTORS, StreamContentCollector
from app.services.chat.chat_service import ChatService
from tests.support.sealed_phone import SealedPhone


@pytest.fixture(autouse=True)
def _local_remote_webui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    monkeypatch.setattr(settings.database, "sqlite_path", str(tmp_path / "data.db"))
    get_deploy_mode.cache_clear()
    from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing

    _reset_capabilities_cache_for_testing()

    from app.database.migrations import ensure_raw_sql_schema
    from app.database.models import Base
    from app.platform_utils import get_database_engine, reset_database_engine

    async def _init_isolated_db() -> None:
        await reset_database_engine()
        engine = get_database_engine()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        # Raw-SQL schemas (conversation recall FTS index, etc.) live outside
        # Base.metadata; without this the chat upsert path hits
        # "no such table: conversation_recall_documents".
        await ensure_raw_sql_schema(engine)

    asyncio.run(_init_isolated_db())

    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()
    asyncio.run(reset_database_engine())


@pytest.fixture
def integration_client() -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(remote_access_router, prefix="/api/v1/remote-access")
    app.include_router(agents_attach_router, prefix="/api/v1/agents")
    app.include_router(agents_streaming_router, prefix="/api/v1/agents")
    app.add_middleware(AuthMiddleware)
    app.add_middleware(E2EEMiddleware)
    with TestClient(app, raise_server_exceptions=True) as client:
        yield client


@pytest.fixture
def phone(integration_client: TestClient) -> SealedPhone:
    return SealedPhone(integration_client)


async def _wait_for_active_session(chat_id: str, *, attempts: int = 100) -> None:
    gateway = get_agent_gateway()
    for _ in range(attempts):
        sessions = gateway.get_active_sessions()
        if any(str(item.get("chatId")) == chat_id for item in sessions):
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"Gateway did not register active session for {chat_id}")


@pytest.fixture
async def active_chat_with_collector() -> AsyncIterator[str]:
    ACTIVE_COLLECTORS.clear()
    chat_id = "integration-hub-chat"
    gateway = get_agent_gateway()

    # Hub session cards must exist as real chats: the pairing-token upgrade
    # enforces chat existence (router.issue_pairing_token -> get_chat_metadata).
    # Gateway-only registration would 404 the upgrade leg of the chain.
    await ChatService.create_or_update_chat(ChatCreate(chat_id=chat_id, last_message="hello"))

    async def long_stream() -> AsyncGenerator[dict[str, object], None]:
        for _ in range(2400):
            await asyncio.sleep(0.05)
            yield {"type": "message", "data": "ping"}

    async def consume_gateway() -> None:
        async for _ in gateway.execute_stream(long_stream(), agent_type="general", session_id=chat_id):
            pass

    gateway_task = asyncio.create_task(consume_gateway())
    collector = StreamContentCollector(chat_id=chat_id, sibling_group_id="integration-sib")
    collector.feed_event({"type": "message", "data": "hello"})

    await _wait_for_active_session(chat_id)

    try:
        yield chat_id
    finally:
        gateway_task.cancel()
        try:
            await gateway_task
        except asyncio.CancelledError:
            pass
        collector.cleanup()
        ACTIVE_COLLECTORS.clear()


class TestMobileHubIntegration:
    @pytest.mark.asyncio
    async def test_hub_list_sessions_upgrade_attach_full_chain(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        chat_id = active_chat_with_collector
        list_token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

        sessions_status, sessions_body = phone.call("GET", "/api/v1/remote-access/mobile/sessions", list_token)
        assert sessions_status == 200
        payload = sessions_body["data"]
        active_sessions = payload["activeSessions"]
        assert any(str(item.get("chatId")) == chat_id for item in active_sessions)

        # 帷幕状态契约：hub 载荷必须携带 curtain（非桌面端 available=False），
        # 移动端看板据此渲染「屏幕已保护」胶囊。
        curtain = payload.get("curtain")
        assert isinstance(curtain, dict), f"mobile hub must expose curtain status: {payload.keys()}"
        assert isinstance(curtain.get("available"), bool), curtain
        assert isinstance(curtain.get("active"), bool), curtain

        upgrade_status, upgrade_body = phone.call(
            "POST",
            "/api/v1/remote-access/pairing-token",
            list_token,
            {"chat_id": chat_id, "purpose": MOBILE_HUB_CONTROL_PURPOSE},
        )
        assert upgrade_status == 200
        scoped_token = upgrade_body["data"]["token"]
        parsed = parse_pairing_token(scoped_token)
        assert parsed is not None
        assert parsed["chat_id"] == chat_id
        assert parsed["purpose"] == MOBILE_HUB_CONTROL_PURPOSE

        attach_status, attach_body = phone.call("GET", f"/api/v1/agents/chat/{chat_id}/attach?multiplexed=true", scoped_token)
        assert attach_status == 200
        snapshot = attach_body["data"]["catchup_snapshot"]
        assert isinstance(snapshot, dict)

        refresh_status, refresh_body = phone.call("POST", "/api/v1/remote-access/pairing-token/refresh", scoped_token)
        assert refresh_status == 200
        refreshed = parse_pairing_token(refresh_body["data"]["token"])
        assert refreshed is not None
        assert refreshed["chat_id"] == chat_id
        assert refreshed["purpose"] == MOBILE_HUB_CONTROL_PURPOSE

    @pytest.mark.asyncio
    async def test_hub_list_upgrade_rejects_inactive_chat(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        _ = active_chat_with_collector
        list_token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
        status, _ = phone.call(
            "POST",
            "/api/v1/remote-access/pairing-token",
            list_token,
            {"chat_id": "chat-not-running", "purpose": MOBILE_HUB_CONTROL_PURPOSE},
        )
        assert status == 404

    @pytest.mark.asyncio
    async def test_scoped_pair_rejects_attach_on_other_chat(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        chat_id = active_chat_with_collector
        scoped_token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        status, _ = phone.call("GET", "/api/v1/agents/chat/other-chat/attach?multiplexed=true", scoped_token)
        assert status == 401

    @pytest.mark.asyncio
    async def test_scoped_pair_reads_the_turn_state_of_its_own_chat(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        """The phone's status page samples this before it decides whether a parked tool-approval card can be brought back."""
        chat_id = active_chat_with_collector
        scoped_token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        path = f"/api/v1/agents/chat/{chat_id}/turn-state"

        status, running = phone.call("GET", path, scoped_token)
        assert status == 200
        assert running["data"] == {"running": True, "awaitingApproval": False}

        ACTIVE_COLLECTORS[chat_id].feed_event(
            {
                "type": "tool_approval_request",
                "messageId": "msg-hub-approval",
                "data": {"actionRequests": [], "reviewConfigs": []},
            }
        )
        _, parked = phone.call("GET", path, scoped_token)
        assert parked["data"] == {"running": True, "awaitingApproval": True}

    @pytest.mark.asyncio
    async def test_scoped_pair_rejects_turn_state_of_other_chat(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        scoped_token = create_pairing_token(chat_id=active_chat_with_collector, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        status, _ = phone.call("GET", "/api/v1/agents/chat/other-chat/turn-state", scoped_token)
        assert status == 401

    @pytest.mark.asyncio
    async def test_scoped_pair_stays_out_of_the_global_session_list(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        """The turn state is per chat so the scoped token needs no view of the other chats' sessions."""
        scoped_token = create_pairing_token(chat_id=active_chat_with_collector, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        status, _ = phone.call("GET", "/api/v1/agents/active-sessions", scoped_token)
        assert status == 401

    def test_hub_list_pair_rejected_on_turn_state_without_upgrade(self, phone: SealedPhone) -> None:
        list_token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
        status, _ = phone.call("GET", "/api/v1/agents/chat/chat-a/turn-state", list_token)
        assert status == 401

    def test_hub_list_pair_rejected_on_attach_without_upgrade(self, phone: SealedPhone) -> None:
        list_token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
        status, _ = phone.call("GET", "/api/v1/agents/chat/chat-a/attach?multiplexed=true", list_token)
        assert status == 401

    def test_pairing_token_requires_identity_on_testclient_loopback(
        self,
        integration_client: TestClient,
    ) -> None:
        """TestClient client IP is not loopback; remote mode requires session or pair token."""
        response = integration_client.post(
            "/api/v1/remote-access/pairing-token",
            headers={"Host": "127.0.0.1:8080"},
            json={"purpose": MOBILE_HUB_LIST_PURPOSE},
        )
        assert response.status_code == 401

    def test_hub_list_token_refresh(self, phone: SealedPhone) -> None:
        list_token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
        status, body = phone.call("POST", "/api/v1/remote-access/pairing-token/refresh", list_token)
        assert status == 200
        refreshed = parse_pairing_token(body["data"]["token"])
        assert refreshed is not None
        assert refreshed["purpose"] == MOBILE_HUB_LIST_PURPOSE

    @pytest.mark.asyncio
    async def test_scoped_pair_steers_matching_chat_auth_only(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        chat_id = active_chat_with_collector
        scoped_token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        status, _ = phone.call("POST", f"/api/v1/agents/chats/{chat_id}/steer", scoped_token, {"message": "continue"})
        assert status != 401

    @pytest.mark.asyncio
    async def test_scoped_pair_rejects_steer_on_other_chat(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        chat_id = active_chat_with_collector
        scoped_token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        status, _ = phone.call("POST", "/api/v1/agents/chats/other-chat/steer", scoped_token, {"message": "continue"})
        assert status == 401

    @pytest.mark.asyncio
    async def test_scoped_pair_cancels_matching_chat_auth_only(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        chat_id = active_chat_with_collector
        scoped_token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        with patch(
            "app.services.agent.gateway.get_agent_gateway",
        ) as mock_get_gateway:
            mock_get_gateway.return_value.interrupt_session.return_value = True
            status, body = phone.call("POST", f"/api/v1/agents/chats/{chat_id}/cancel", scoped_token)
        assert status == 200
        assert body["success"] is True

    @pytest.mark.asyncio
    async def test_scoped_pair_rejects_cancel_on_other_chat(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        chat_id = active_chat_with_collector
        scoped_token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        status, _ = phone.call("POST", "/api/v1/agents/chats/other-chat/cancel", scoped_token)
        assert status == 401

    @pytest.mark.asyncio
    async def test_scoped_pair_cancel_interrupts_real_gateway_session(
        self,
        phone: SealedPhone,
        active_chat_with_collector: str,
    ) -> None:
        """Full chain: scoped pair token → chat cancel → real gateway interrupt (no mocks)."""
        chat_id = active_chat_with_collector
        scoped_token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        gateway = get_agent_gateway()

        cancel_status, body = phone.call("POST", f"/api/v1/agents/chats/{chat_id}/cancel", scoped_token)
        assert cancel_status == 200
        assert body["success"] is True
        assert body["data"]["cancelled"] is True
        assert body["data"]["chat_id"] == chat_id

        for _ in range(50):
            sessions = gateway.get_active_sessions()
            if not any(str(item.get("chatId")) == chat_id for item in sessions):
                break
            await asyncio.sleep(0.02)
        else:
            raise AssertionError(f"Gateway session still active after cancel for {chat_id}")
