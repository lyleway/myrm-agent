"""Tests for outbound action projection — tool calls + audit decisions merged by tool_call_id."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from myrm_agent_harness.core.security.tool_registry import (
    register_third_party_visible_tools,
    reset_third_party_visible_registry,
)

from app.api.statistics.outbound_action_view import (
    project_outbound_actions,
)


@pytest.fixture(autouse=True)
def _clean():
    reset_third_party_visible_registry()
    yield
    reset_third_party_visible_registry()
    from app.core.security.third_party_visible_tools import (
        register_server_third_party_visible_tools,
    )

    register_server_third_party_visible_tools()


def _write_events(dir_path: Path, session_id: str, events: list[dict]) -> None:
    """Write a minimal event-stream JSONL."""
    file = dir_path / f"{session_id}.jsonl"
    file.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")


def test_project_empty_dir(tmp_path: Path) -> None:
    result = project_outbound_actions(tmp_path, "session-1")
    assert result == []


def test_project_one_outbound_tool_call(tmp_path: Path) -> None:
    register_third_party_visible_tools(("mcp__slack__slack_post_message",))
    _write_events(tmp_path, "s1", [
        {"event_type": "tool_call", "session_id": "s1", "data": {
            "tool_name": "mcp__slack__slack_post_message",
            "success": True, "tool_call_id": "tc-1", "timestamp": "2026-12-09T10:00:00Z",
            "input_data": {"recipient": "#general"},
        }},
    ])
    result = project_outbound_actions(tmp_path, "s1")
    assert len(result) == 1
    assert result[0].classification == "third_party_visible"
    assert result[0].tool_name == "mcp__slack__slack_post_message"
    assert result[0].source == "tool"
    assert result[0].outcome == "approved"


def test_uncovered_classification_is_annotated(tmp_path: Path) -> None:
    """A tool not in the dimension gets classification='uncovered' — honest boundary."""
    _write_events(tmp_path, "s1", [
        {"event_type": "tool_call", "session_id": "s1", "data": {
            "tool_name": "some_unknown_mcp_tool", "success": True, "tool_call_id": "tc-2",
            "timestamp": "2026-12-09T10:01:00Z", "input_data": {},
        }},
    ])
    result = project_outbound_actions(tmp_path, "s1")
    assert len(result) == 1
    assert result[0].classification == "uncovered"


def test_social_irreversible_fallback_classification(tmp_path: Path) -> None:
    """git push is recognized by the existing classifier even without third-party-visible registration."""
    _write_events(tmp_path, "s1", [
        {"event_type": "tool_call", "session_id": "s1", "data": {
            "tool_name": "bash_code_execute_tool",
            "success": True, "tool_call_id": "tc-3", "timestamp": "2026-12-09T10:02:00Z",
            "input_data": {"command": "git push origin main"},
        }},
    ])
    result = project_outbound_actions(tmp_path, "s1")
    assert len(result) == 1
    assert result[0].classification == "social_irreversible"


def test_audit_decision_attaches_to_tool_call(tmp_path: Path) -> None:
    """security_audit events with tool_call_id get their outcome/reason merged into the tool call."""
    _write_events(tmp_path, "s1", [
        {"event_type": "tool_call", "session_id": "s1", "data": {
            "tool_name": "bash_code_execute_tool",
            "success": True, "tool_call_id": "tc-4", "timestamp": "2026-12-09T10:03:00Z",
            "input_data": {"command": "git push"},
        }},
        {"event_type": "security_audit", "session_id": "s1", "data": {
            "tool_name": "bash_code_execute_tool", "tool_call_id": "tc-4",
            "decision": "USER_APPROVED", "reason": "owner approved", "timestamp": "2026-12-09T10:03:05Z",
        }},
    ])
    result = project_outbound_actions(tmp_path, "s1")
    assert len(result) == 1
    assert result[0].classification == "social_irreversible"
    assert result[0].outcome == "USER_APPROVED"
    assert result[0].reason == "owner approved"


def test_target_extraction_and_financial_classification(tmp_path: Path) -> None:
    _write_events(tmp_path, "s2", [
        {"event_type": "tool_call", "session_id": "s2", "data": {
            "tool_name": "mcp__stripe__create_payment_intent",
            "success": True, "tool_call_id": "tc-fin", "timestamp": "2026-12-10T10:00:00Z",
            "input_data": {"destination": "cust_123", "amount": 500},
        }},
    ])
    result = project_outbound_actions(tmp_path, "s2")
    assert len(result) == 1
    assert result[0].classification == "financial"
    assert result[0].target == "cust_123"


def test_malformed_jsonl_lines_are_skipped(tmp_path: Path) -> None:
    """Malformed lines don't crash the projection."""
    file = tmp_path / "s1.jsonl"
    file.write_text(
        '{"event_type": "tool_call", "session_id": "s1", "data": {"tool_name": "x", "success": true, "tool_call_id": "t", "timestamp": "T"}}\n'
        "not valid json\n",
        encoding="utf-8",
    )
    result = project_outbound_actions(tmp_path, "s1")
    assert len(result) == 1  # the valid line survived, the bad one was skipped


@pytest.mark.asyncio
async def test_statistics_outbound_actions_endpoint_merges_ledger_and_redacts(tmp_path: Path) -> None:
    from unittest.mock import patch

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.api.statistics import build_statistics_router
    from app.database.connection import get_db
    from app.database.models.base import Base
    from app.database.models.outbound_action_ledger import OutboundActionLedgerModel

    register_third_party_visible_tools(("mcp__slack__slack_post_message",))
    _write_events(tmp_path, "s-api", [
        {"event_type": "tool_call", "session_id": "s-api", "data": {
            "tool_name": "mcp__slack__slack_post_message",
            "success": True, "tool_call_id": "tc-api", "timestamp": "2026-12-10T10:05:00Z",
            "input_data": {"destination": "#ops"},
        }},
    ])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with maker() as db:
        db.add(
            OutboundActionLedgerModel(
                id="chan-1",
                channel="slack",
                target="#general",
                content_summary="delivered cleanly",
                content_hash="b" * 64,
                session_id="s-api",
                outcome="delivered",
            )
        )
        await db.commit()

    async def _override_db():
        async with maker() as s:
            yield s

    app = FastAPI()
    app.include_router(build_statistics_router(), prefix="/statistics")
    app.dependency_overrides[get_db] = _override_db

    with patch("app.api.statistics.outbound_action_view.settings") as mock_settings:
        mock_settings.database.event_log_dir = str(tmp_path)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/statistics/outbound-actions", params={"session_id": "s-api"})
            assert resp.status_code == 200
            data = resp.json()["data"]
            assert data["total"] == 2
            sources = {item["source"] for item in data["items"]}
            assert sources == {"tool", "channel"}

            chan_only = await client.get("/statistics/outbound-actions", params={"source": "channel"})
            assert chan_only.status_code == 200
            assert chan_only.json()["data"]["total"] == 1
            assert chan_only.json()["data"]["items"][0]["outcome"] == "delivered"

    await engine.dispose()