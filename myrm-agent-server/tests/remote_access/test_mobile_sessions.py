"""手机 hub 会话列表端点单测 — 配对门禁、载荷装配与帷幕状态块。

[INPUT]
- app.api.remote_access.router.mobile_sessions（POS: 手机 hub 会话列表路由）
- app.services.locked_use.curtain_bridge.SHELL_PID_ENV（POS: 壳存活判定的跨进程契约名）

[OUTPUT]
- 远程暴露下的配对令牌门禁、本机可信区免配对、最近会话与 agent 名称装配
- 帷幕状态块：无桥时不可用、读真实状态文件、壳失联时不声称受保护、
  状态文件是合法 JSON 却不是对象时 hub 照常返回 200 且帷幕不可用

[POS]
路由层行为回归：真实路由函数 + 真实状态文件，会话与 agent 名称装配用替身。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.api.remote_access.router import mobile_sessions
from app.remote_access.pairing import MOBILE_HUB_LIST_PURPOSE, create_pairing_token
from app.remote_access.trust_zone import TrustZone
from app.services.locked_use.curtain_bridge import SHELL_PID_ENV
from tests.support.curtain_watcher import dead_process_pid

_MOBILE_SESSIONS_PATH = "/api/v1/remote-access/mobile/sessions"


def _mock_request(*, trust_zone: str, e2ee_pair_token: str | None = None) -> MagicMock:
    """A request as the route sees it: ``e2ee_pair_token`` is the token its E2EE session carried."""
    request = MagicMock()
    request.state.trust_zone = trust_zone
    request.state.session_username = None
    request.state.e2ee_pair_token = e2ee_pair_token
    request.url.path = _MOBILE_SESSIONS_PATH
    return request


def _response_body(result: object) -> dict[str, object]:
    if hasattr(result, "body"):
        return json.loads(result.body)
    if isinstance(result, dict):
        return result
    raise TypeError(f"Unexpected mobile_sessions result type: {type(result)!r}")


def _stub_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralize hub payload assembly for auth-semantics tests."""
    monkeypatch.setattr(
        "app.remote_access.mobile_hub_payload.resolve_agent_display_names",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        "app.remote_access.mobile_hub_payload.build_recent_sessions",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "app.remote_access.mobile_hub_payload.count_pending_task_approvals",
        AsyncMock(return_value=0),
    )


@pytest.mark.asyncio
async def test_mobile_sessions_requires_pair_on_remote_exposed() -> None:
    request = _mock_request(trust_zone=TrustZone.REMOTE_EXPOSED.value)

    with pytest.raises(HTTPException) as exc_info:
        await mobile_sessions(request)

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_mobile_sessions_accepts_valid_pair_on_remote_exposed(monkeypatch: pytest.MonkeyPatch) -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    request = _mock_request(trust_zone=TrustZone.REMOTE_EXPOSED.value, e2ee_pair_token=token)

    gateway = MagicMock()
    gateway.get_active_sessions.return_value = []
    gateway.config.max_per_user = 2
    gateway.get_available_slots.return_value = 2
    monkeypatch.setattr("app.api.remote_access.router.get_agent_gateway", lambda: gateway)
    _stub_payload(monkeypatch)

    result = await mobile_sessions(request)
    body = _response_body(result)
    assert body["success"] is True
    assert body["data"]["availableSlots"] == 2


@pytest.mark.asyncio
async def test_mobile_sessions_allows_local_trusted_without_pair(monkeypatch: pytest.MonkeyPatch) -> None:
    request = _mock_request(trust_zone=TrustZone.LOCAL_TRUSTED.value)

    gateway = MagicMock()
    gateway.get_active_sessions.return_value = []
    gateway.config.max_per_user = 2
    gateway.get_available_slots.return_value = 2
    monkeypatch.setattr("app.api.remote_access.router.get_agent_gateway", lambda: gateway)
    _stub_payload(monkeypatch)

    result = await mobile_sessions(request)
    body = _response_body(result)
    assert body["success"] is True


@pytest.mark.asyncio
async def test_mobile_sessions_assembles_recent_with_agent_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Active cards get agentName injected; finished chats (minus active ones) form recentSessions."""
    request = _mock_request(trust_zone=TrustZone.LOCAL_TRUSTED.value)

    gateway = MagicMock()
    gateway.get_active_sessions.return_value = [
        {"chatId": "c-active", "agentType": "general", "elapsedSeconds": 2.0, "agentId": "a1"},
    ]
    gateway.config.max_per_user = 3
    gateway.get_available_slots.return_value = 2
    monkeypatch.setattr("app.api.remote_access.router.get_agent_gateway", lambda: gateway)

    agent_row = MagicMock()
    agent_row.id = "a1"
    agent_row.display_name = "Research Agent"
    monkeypatch.setattr(
        "app.services.agent.agent_service.AgentService.get_agent_list",
        AsyncMock(return_value=([agent_row], 1)),
    )

    active_chat = MagicMock()
    active_chat.id = "c-active"
    active_chat.title = "Still Running"
    active_chat.agent_id = "a1"
    active_chat.updated_at = datetime(2026, 10, 2, 3, 0, 0)
    finished_chat = MagicMock()
    finished_chat.id = "c-done"
    finished_chat.title = "Finished Report"
    finished_chat.agent_id = "a1"
    finished_chat.updated_at = datetime(2026, 10, 2, 2, 0, 0)
    monkeypatch.setattr(
        "app.services.chat.chat_service.ChatService.get_chat_list",
        AsyncMock(return_value=([active_chat, finished_chat], 2)),
    )

    result = await mobile_sessions(request)
    body = _response_body(result)
    data = body["data"]

    assert data["activeSessions"][0]["agentName"] == "Research Agent"
    # 活跃会话不重复出现在最近完成区
    assert [item["chatId"] for item in data["recentSessions"]] == ["c-done"]
    assert data["recentSessions"][0] == {
        "chatId": "c-done",
        "title": "Finished Report",
        "agentId": "a1",
        "agentName": "Research Agent",
        "updatedAt": "2026-10-02T02:00:00",
    }


def _stub_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = MagicMock()
    gateway.get_active_sessions.return_value = []
    gateway.config.max_per_user = 2
    gateway.get_available_slots.return_value = 2
    monkeypatch.setattr("app.api.remote_access.router.get_agent_gateway", lambda: gateway)
    _stub_payload(monkeypatch)


@pytest.mark.asyncio
async def test_mobile_sessions_reports_curtain_unavailable_without_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非桌面端部署（无状态桥）：curtain.available=False，手机端据此隐藏帷幕胶囊。"""
    monkeypatch.delenv("MYRM_CURTAIN_STATE_FILE", raising=False)
    _stub_gateway(monkeypatch)

    result = await mobile_sessions(_mock_request(trust_zone=TrustZone.LOCAL_TRUSTED.value))
    curtain = _response_body(result)["data"]["curtain"]

    assert curtain == {"available": False, "active": False}


@pytest.mark.asyncio
async def test_mobile_sessions_survives_a_state_file_that_is_not_an_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """状态文件被外部改成合法但非对象的 JSON：hub 照常返回，帷幕按不可用呈现，而不是整个 hub 加载失败。"""
    state_file = tmp_path / "curtain_state.json"
    state_file.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("MYRM_CURTAIN_STATE_FILE", str(state_file))
    _stub_gateway(monkeypatch)

    result = await mobile_sessions(_mock_request(trust_zone=TrustZone.LOCAL_TRUSTED.value))
    data = _response_body(result)["data"]

    assert result.status_code == 200
    assert isinstance(data, dict)
    assert data["curtain"] == {"available": False, "active": False}


def _write_active_curtain_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """壳最后一次写下的状态：帷幕 active（壳进程是否还活着由各用例决定）。"""
    state_file = tmp_path / "curtain_state.json"
    state_file.write_text(
        json.dumps(
            {
                "active": True,
                "autoEngaged": True,
                "lastPhysicalInputMs": 0,
                "pendingAutoUnlock": False,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("MYRM_CURTAIN_STATE_FILE", str(state_file))


@pytest.mark.asyncio
async def test_mobile_sessions_reports_live_curtain_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """桌面端部署：hub payload 透出真实帷幕态（无人值守时手机可见「屏幕已保护」）。"""
    _write_active_curtain_state(tmp_path, monkeypatch)
    monkeypatch.setenv(SHELL_PID_ENV, str(os.getpid()))
    _stub_gateway(monkeypatch)

    result = await mobile_sessions(_mock_request(trust_zone=TrustZone.LOCAL_TRUSTED.value))
    curtain = _response_body(result)["data"]["curtain"]

    assert curtain == {"available": True, "active": True}


@pytest.mark.asyncio
async def test_mobile_sessions_stops_claiming_protection_when_the_shell_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """桌面壳崩溃后状态文件仍写着 active:true：手机端不得继续显示「屏幕已保护」。"""
    _write_active_curtain_state(tmp_path, monkeypatch)
    monkeypatch.setenv(SHELL_PID_ENV, str(dead_process_pid()))
    _stub_gateway(monkeypatch)

    result = await mobile_sessions(_mock_request(trust_zone=TrustZone.LOCAL_TRUSTED.value))
    curtain = _response_body(result)["data"]["curtain"]

    assert curtain["available"] is True
    assert curtain["active"] is False
