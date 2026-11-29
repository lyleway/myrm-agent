"""SHPOIB HITL attach replay and attach stream lifecycle integration tests (no Chrome/LLM).

Guards the server-side path LIVE Chrome E2E depends on when UI multiplex/SSE
is flaky: pending tool_approval_request → collector replay → hitl-probe / attach,
and the attach stream's own lifecycle: it ends with the turn and it says it is alive while the turn is silent.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from myrm_agent_harness.agent.streaming.stream_buffer import HEARTBEAT_FRAME

from app.api.agents.general_agent import active_sessions
from app.api.agents.general_agent.active_sessions import attach_to_chat, get_chat_turn_state
from app.schemas.streaming import SSE_RESPONSE_HEADERS
from app.services.agent.gateway import get_agent_gateway
from app.services.agent.streaming_support.stream_collector import ACTIVE_COLLECTORS, StreamContentCollector
from tests.support.minimal_app import build_minimal_app


def _approval_event() -> dict[str, object]:
    return {
        "type": "tool_approval_request",
        "messageId": "msg-shpoib-1",
        "data": {
            "actionRequests": [
                {
                    "action": "bash_code_execute_tool",
                    "args": {"command": "curl -sS http://127.0.0.1:9/ALLOWLIST_LIVE_PROBE"},
                    "description": "Run curl probe",
                }
            ],
            "reviewConfigs": [{}],
        },
    }


@pytest.fixture(autouse=True)
def _clear_active_collectors() -> Iterator[None]:
    ACTIVE_COLLECTORS.clear()
    yield
    ACTIVE_COLLECTORS.clear()


def test_attach_subscribe_replays_pending_tool_approval_request() -> None:
    """Unit-level guard for attach SSE replay without opening the infinite stream."""
    chat_id = "chat-shpoib-attach-replay"
    collector = StreamContentCollector(chat_id=chat_id)
    collector.feed_event(_approval_event())
    assert collector.has_pending_hitl_replay() is True

    _snapshot, queue = collector.subscribe()
    replay = queue.get_nowait()
    assert replay.get("type") == "tool_approval_request"
    assert replay.get("messageId") == "msg-shpoib-1"
    collector.cleanup()


def test_settled_tool_approval_is_no_longer_replayed_to_a_new_subscriber() -> None:
    """The card was answered: a page that attaches before the resumed run registers its own collector must not get it again."""
    collector = StreamContentCollector(chat_id="chat-settled-card")
    collector.feed_event({"type": "clarification_required", "messageId": "msg-c", "data": {}})
    collector.feed_event(_approval_event())

    collector.settle_tool_approvals()

    assert collector.has_pending_tool_approval() is False
    _snapshot, queue = collector.subscribe()
    assert [queue.get_nowait().get("type") for _ in range(queue.qsize())] == ["clarification_required"]
    collector.cleanup()


def test_attach_multiplexed_returns_catchup_snapshot(client: TestClient) -> None:
    chat_id = "chat-shpoib-multiplexed"
    collector = StreamContentCollector(chat_id=chat_id)
    collector.feed_event({"type": "message", "data": "partial"})
    collector.feed_event(_approval_event())

    response = client.get(f"/api/v1/agents/chat/{chat_id}/attach?multiplexed=true")
    assert response.status_code == 200
    body = response.json()
    snapshot = body.get("data", {}).get("catchup_snapshot")
    assert isinstance(snapshot, dict)
    assert snapshot.get("content") == "partial"
    assert collector.has_pending_hitl_replay() is True
    collector.cleanup()


def test_attach_returns_404_when_collector_missing(client: TestClient) -> None:
    response = client.get("/api/v1/agents/chat/chat-missing-collector/attach")
    assert response.status_code == 404


def test_hitl_probe_exposes_pending_interrupt_events() -> None:
    chat_id = "chat-hitl-probe-pending"
    collector = StreamContentCollector(chat_id=chat_id)
    collector.feed_event(_approval_event())

    app = build_minimal_app(preset="security")
    with patch("app.api.security.test_fixtures.is_local_mode", return_value=True):
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/security/allowlist/test/hitl-probe?chat_id={chat_id}",
            )
    assert response.status_code == 200
    body = response.json()
    assert body.get("collector_active") is True
    assert body.get("pending_hitl_replay") is True
    pending = body.get("pending_interrupt_events")
    assert isinstance(pending, list) and len(pending) >= 1
    assert pending[0].get("type") == "tool_approval_request"
    collector.cleanup()


def _turn_state(client: TestClient, chat_id: str) -> dict[str, bool]:
    response = client.get(f"/api/v1/agents/chat/{chat_id}/turn-state")
    assert response.status_code == 200
    state: dict[str, bool] = response.json()["data"]
    assert set(state) == {"running", "awaitingApproval"}
    return state


def test_turn_state_reports_the_chat_parked_behind_a_tool_approval(client: TestClient) -> None:
    """A parked turn has released its gateway session: this state is how a reloaded page learns the card can be brought back."""
    chat_id = "chat-parked-behind-approval"
    collector = StreamContentCollector(chat_id=chat_id)
    collector.feed_event(_approval_event())

    assert _turn_state(client, chat_id) == {"running": False, "awaitingApproval": True}


def test_turn_state_reports_a_running_turn_without_an_approval_card(client: TestClient) -> None:
    chat_id = "chat-running-turn"
    gateway = get_agent_gateway()
    gateway.reserve_session(chat_id)
    try:
        assert _turn_state(client, chat_id) == {"running": True, "awaitingApproval": False}
    finally:
        gateway.release_session(chat_id)


def test_turn_state_ignores_the_approval_card_of_another_chat(client: TestClient) -> None:
    StreamContentCollector(chat_id="chat-parked-elsewhere").feed_event(_approval_event())

    assert _turn_state(client, "chat-without-turn") == {"running": False, "awaitingApproval": False}


def test_turn_state_leaves_out_a_chat_without_a_tool_approval_to_hand_back(client: TestClient) -> None:
    """Only a tool-approval card needs the collector: a plain run, a clarification and an approval record are restored elsewhere."""
    parked_elsewhere: dict[str, dict[str, object]] = {
        "chat-plain-run": {"type": "message", "data": "partial"},
        "chat-clarification": {"type": "clarification_required", "messageId": "msg-c", "data": {}},
        "chat-approval-record": {"type": "approval_required", "messageId": "msg-a", "data": {}},
    }
    for chat_id, event in parked_elsewhere.items():
        StreamContentCollector(chat_id=chat_id).feed_event(event)

    for chat_id in parked_elsewhere:
        assert _turn_state(client, chat_id)["awaitingApproval"] is False


def test_turn_state_drops_the_chat_once_the_resumed_run_took_over(client: TestClient) -> None:
    """Approve starts a new collector for the chat, so the page that reloads afterwards is not offered the answered card."""
    chat_id = "chat-approved-and-resumed"
    parked = StreamContentCollector(chat_id=chat_id)
    parked.feed_event(_approval_event())
    assert _turn_state(client, chat_id)["awaitingApproval"] is True

    StreamContentCollector(chat_id=chat_id).feed_event({"type": "message", "data": "resumed"})

    assert _turn_state(client, chat_id)["awaitingApproval"] is False
    parked.cleanup()
    assert chat_id in ACTIVE_COLLECTORS


def test_sse_response_headers_enable_shpoib_cross_origin_reads() -> None:
    assert SSE_RESPONSE_HEADERS.get("Cross-Origin-Resource-Policy") == "cross-origin"


def test_sse_response_headers_keep_a_compressing_proxy_from_buffering_the_stream() -> None:
    """The Next.js server that relays ``/api/v1`` gzips what it may; a quiet attach stream would then deliver nothing."""
    directives = {part.strip() for part in SSE_RESPONSE_HEADERS["Cache-Control"].split(",")}
    assert {"no-cache", "no-transform"} <= directives


async def _next_chunk(body: AsyncIterator[str | bytes | memoryview]) -> str:
    chunk = await anext(body)
    return chunk if isinstance(chunk, str) else bytes(chunk).decode()


class _FakeRequest:
    """Minimal Request stand-in: never disconnected."""

    def __init__(self) -> None:
        self.state = SimpleNamespace(auth_source=None)

    async def is_disconnected(self) -> bool:
        return False


@pytest.mark.asyncio
async def test_turn_state_endpoint_rejects_a_pair_bound_to_another_chat_by_itself() -> None:
    """The auth middleware already refuses a mismatching path; the endpoint must not rely on that alone."""
    request = _FakeRequest()
    request.state.auth_source = "pair_token"
    request.state.pair_bound_chat_id = "chat-bound"

    with pytest.raises(HTTPException) as refused:
        await get_chat_turn_state("chat-other", request)  # type: ignore[arg-type]
    assert refused.value.status_code == 401


@pytest.mark.asyncio
async def test_attach_stream_terminates_after_collector_cleanup() -> None:
    """After a turn finalizes (collector removed), the attach SSE stream must end.

    An attach stream that stayed open after `collector.cleanup()` would leave
    `consumeStream` without EOF and the chat store's `loading` flag never reset.
    """
    chat_id = "chat-attach-terminates-on-cleanup"
    collector = StreamContentCollector(chat_id=chat_id)
    try:
        collector.feed_event({"type": "message", "data": "partial"})

        response = await attach_to_chat(chat_id, _FakeRequest())  # type: ignore[arg-type]
        assert isinstance(response, StreamingResponse)
        body = aiter(response.body_iterator)

        # 1. catchup_snapshot is yielded first
        first = await _next_chunk(body)
        assert "catchup_snapshot" in first

        # 2. Real-time event is streamed while collector is active
        collector.feed_event({"type": "message", "data": "live-chunk"})
        second = await _next_chunk(body)
        assert "live-chunk" in second

        # 3. Once the turn finalizes, the stream must terminate promptly
        collector.cleanup()
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(_next_chunk(body), timeout=5)
    finally:
        collector.cleanup()


async def _end_attach_stream(collector: StreamContentCollector, body: AsyncIterator[str | bytes | memoryview]) -> None:
    """Finish the turn and drain the stream, so the route's own cleanup (unsubscribe) runs inside the test."""
    collector.cleanup()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(_next_chunk(body), timeout=5)


@pytest.mark.asyncio
async def test_attach_stream_sends_the_keep_alive_frame_while_the_turn_is_silent(monkeypatch: pytest.MonkeyPatch) -> None:
    """A page attached to a turn that sends nothing tells it from a dead connection by the frames that keep coming.

    The page's stream consumer treats a stream that carries no frame for three keep-alive intervals as dead, so an attach
    stream that stays quiet through a long silent stretch (a model thinking, a hook holding the run) would be torn down.
    The frame is due on its own interval, not whenever the stream next looks for a departed client.
    """
    monkeypatch.setattr(active_sessions, "HEARTBEAT_INTERVAL_SEC", 0.1)
    monkeypatch.setattr(active_sessions, "_DISCONNECT_POLL_SEC", 60.0)
    chat_id = "chat-attach-keep-alive-when-silent"
    collector = StreamContentCollector(chat_id=chat_id)
    try:
        response = await attach_to_chat(chat_id, _FakeRequest())  # type: ignore[arg-type]
        assert isinstance(response, StreamingResponse)
        body = aiter(response.body_iterator)
        assert "catchup_snapshot" in await _next_chunk(body)

        # The turn does nothing: the stream keeps saying so, again and again.
        for _ in range(3):
            assert await asyncio.wait_for(_next_chunk(body), timeout=5) == HEARTBEAT_FRAME

        await _end_attach_stream(collector, body)
    finally:
        collector.cleanup()


@pytest.mark.asyncio
async def test_attach_stream_sends_the_keep_alive_frame_only_after_a_quiet_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every event restarts the quiet interval: a turn that is producing needs no keep-alive frame between its events."""
    monkeypatch.setattr(active_sessions, "HEARTBEAT_INTERVAL_SEC", 1.0)
    chat_id = "chat-attach-keep-alive-after-quiet"
    collector = StreamContentCollector(chat_id=chat_id)
    try:
        response = await attach_to_chat(chat_id, _FakeRequest())  # type: ignore[arg-type]
        assert isinstance(response, StreamingResponse)
        body = aiter(response.body_iterator)
        assert "catchup_snapshot" in await _next_chunk(body)

        # Together the pauses outlast one interval, each of them is half of it: a frame sent on a fixed tick would show up
        # between two events, a frame sent after a quiet interval does not.
        for index in range(3):
            await asyncio.sleep(0.5)
            collector.feed_event({"type": "message", "data": f"live-chunk-{index}"})
            assert f"live-chunk-{index}" in await asyncio.wait_for(_next_chunk(body), timeout=5)

        assert await asyncio.wait_for(_next_chunk(body), timeout=5) == HEARTBEAT_FRAME

        await _end_attach_stream(collector, body)
    finally:
        collector.cleanup()
