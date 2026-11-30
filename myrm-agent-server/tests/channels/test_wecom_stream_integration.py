"""End-to-end integration test: WeCom AI Bot and Self-built streaming pipeline with Router."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator, Callable
from unittest.mock import AsyncMock

import pytest

from app.channels.core.bus import MessageBus
from app.channels.protocols.pairing import PairingRole, PairingStatus
from app.channels.providers.wecom.aibot_channel import (
    WeComAiBotChannel,
    WeComStreamState,
)
from app.channels.providers.wecom.channel import WeComChannel
from app.channels.routing.message_effects import MessageEffects
from app.channels.routing.router import AgentRouter
from app.channels.routing.session_gate import SessionGateConfig
from app.channels.types import (
    InboundMessage,
    OutboundMessage,
    ProgressUpdate,
    StreamingText,
)


async def _eventually(condition: Callable[[], bool], *, timeout: float = 30.0) -> None:
    """Wait until ``condition`` holds: a loaded machine only makes the wait longer, a condition that never holds fails."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "the condition did not hold in time"
        await asyncio.sleep(0.02)


class StubPairingStore:
    async def resolve(self, channel: str, sender_id: str) -> str | None:
        return "test-user"

    async def bind(self, channel: str, sender_id: str, user_id: str, **kwargs: object) -> None:
        pass

    async def unbind(self, channel: str, sender_id: str) -> None:
        pass

    async def get_status(self, channel: str, sender_id: str) -> str | None:
        return "active"

    async def get_pairing_detail(self, channel: str, sender_id: str) -> tuple[PairingStatus, PairingRole, int | None] | None:
        return PairingStatus.ACTIVE, PairingRole.MEMBER, None


class StubStreamingExecutor:
    async def execute_stream(
        self,
        msg: InboundMessage,
        user_id: str,
        **kwargs: object,
    ) -> AsyncGenerator[ProgressUpdate | StreamingText | OutboundMessage]:
        # 1. Progress step
        yield ProgressUpdate(
            label="searching documentation for api",
        )
        await asyncio.sleep(0.01)

        # 2. Streaming text with thinking tokens
        yield StreamingText(
            text="<think>Planning the response...</think>Here is the detailed result for WeCom integration.",
        )
        await asyncio.sleep(0.01)

        # 3. Final answer
        yield OutboundMessage(
            channel=msg.channel,
            recipient_id=msg.chat_id or msg.sender_id,
            content="Here is the detailed result for WeCom integration.",
            user_id=user_id,
        )


@pytest.mark.asyncio
async def test_wecom_aibot_long_answer_finishes_the_stream_with_chunk_one_and_sends_the_rest_in_order() -> None:
    """The router finalizes the placeholder with the first chunk and publishes every further chunk as a message."""
    bus = MessageBus()
    ch = WeComAiBotChannel(bot_id="test_bot", secret="test_secret")
    mock_ws = AsyncMock()
    ch._ws = mock_ws
    bus.register_channel(ch)
    await bus.start()
    try:
        stream_id = await ch.send_placeholder("chat_long", "Thinking...", thread_id="req_long")
        assert stream_id is not None

        # CJK text counts 3 UTF-8 bytes a character, so this answer needs three chunks of the byte limit.
        answer = "长" * (ch.render_style.max_text_length // 3 * 2 + 100)
        msg = OutboundMessage(channel="wecom_aibot", recipient_id="chat_long", content=answer, user_id="u_long")
        await MessageEffects(bus).edit_placeholder("wecom_aibot", "chat_long", stream_id, msg)

        for _ in range(100):
            frames = [json.loads(call[0][0]) for call in mock_ws.send.call_args_list]
            if sum(frame.get("cmd") == "aibot_send_msg" for frame in frames) == 2:
                break
            await asyncio.sleep(0.02)
    finally:
        await bus.stop()

    proactive = [f["body"]["text"]["content"] for f in frames if f.get("cmd") == "aibot_send_msg"]
    finished = [
        f["body"]["stream"]["content"]
        for f in frames
        if f.get("cmd") == "aibot_respond_msg" and f["body"]["stream"].get("finish") is True
    ]
    assert len(finished) == 1
    assert len(proactive) == 2
    assert finished[0] + "".join(proactive) == answer


@pytest.mark.asyncio
async def test_wecom_aibot_reconnect_recovery_integration() -> None:
    """Integration: stream marked is_force_closed during WS drop delivers final answer upon completion."""
    bus = MessageBus()
    ch = WeComAiBotChannel(bot_id="test_bot", secret="test_secret")
    mock_ws = AsyncMock()
    ch._ws = mock_ws
    bus.register_channel(ch)
    await bus.start()

    # Pre-mark stream as force closed (simulating reconnect drop)
    ch._active_streams["stream_reconnect"] = WeComStreamState(
        stream_id="stream_reconnect",
        chat_id="chat_rec",
        req_id="req_rec",
        is_force_closed=True,
    )

    router = AgentRouter(
        bus=bus,
        pairing_store=StubPairingStore(),  # type: ignore[arg-type]
        agent_executor=StubStreamingExecutor(),
        session_gate_config=SessionGateConfig(debounce_window_ms=0),
    )
    router._running = True
    consume_task = asyncio.create_task(router._consume_loop())

    inbound = InboundMessage(
        channel="wecom_aibot",
        chat_id="chat_rec",
        sender_id="u_rec",
        content="query during reconnect",
        thread_id="req_rec",
        metadata={"message_id": "stream_reconnect", "req_id": "req_rec"},
    )
    await ch._dispatch_inbound(inbound)

    def sent_payloads() -> list[dict[str, object]]:
        return [json.loads(call[0][0]) for call in mock_ws.send.call_args_list]

    # In force-closed state, respond_msg finishes the stream
    await _eventually(lambda: any(p.get("cmd") == "aibot_respond_msg" for p in sent_payloads()))

    router._running = False
    consume_task.cancel()
    try:
        await consume_task
    except asyncio.CancelledError:
        pass
    await bus.stop()


@pytest.mark.asyncio
async def test_wecom_self_built_router_no_zombie_integration() -> None:
    bus = MessageBus()
    ch = WeComChannel(corp_id="corp1", corp_secret="sec1", agent_id="10001")
    bus.register_channel(ch)
    await bus.start()

    # Mock _api_send to capture outbound messages
    sent_api_calls: list[dict[str, object]] = []

    ch._access_token = "valid_mock_token"
    ch._token_expires_at = 9999999999.0

    async def _mock_api_send(touser: str, msgtype: str, content: dict[str, object], **kwargs: object) -> bool:
        sent_api_calls.append({"touser": touser, "msgtype": msgtype, "content": content})
        return True

    ch._api_send = _mock_api_send  # type: ignore[assignment]

    router = AgentRouter(
        bus=bus,
        pairing_store=StubPairingStore(),  # type: ignore[arg-type]
        agent_executor=StubStreamingExecutor(),
        session_gate_config=SessionGateConfig(debounce_window_ms=0),
    )
    router._running = True
    consume_task = asyncio.create_task(router._consume_loop())

    inbound = InboundMessage(
        channel="wecom",
        chat_id="user_2",
        sender_id="user_2",
        content="hello",
        metadata={"message_id": "m_self_built"},
    )
    await ch._dispatch_inbound(inbound)
    await _eventually(lambda: len(sent_api_calls) >= 1)
    await asyncio.sleep(0.1)

    # Verify NO zombie placeholder "Thinking..." was sent, only final result delivered
    assert len(sent_api_calls) == 1
    assert "detailed result for WeCom integration" in str(sent_api_calls[0]["content"])

    router._running = False
    consume_task.cancel()
    try:
        await consume_task
    except asyncio.CancelledError:
        pass
    await bus.stop()
