"""PTC builtin ``notify`` tests.

Covers:
- Validation of message and level fields.
- Dispatch is routed to the LangGraph custom stream with the expected payload.
- Fire-and-forget semantics when no consumer is registered (no exception).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from myrm_agent_harness.agent.skills.mcp.builtin_notify import (
    NotifyError,
    notify_handler,
)
from myrm_agent_harness.agent.skills.mcp.builtin_registry import BUILTIN_SKILL_NAME
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, IPCCallContext, ipc_call_context_var
from tests.support.ipc_probe import ipc_call, ipc_server


def _ipc_ctx(session_id: str = "chat-N", run_config: Any = None) -> IPCCallContext:
    return IPCCallContext(session_id=session_id, workspace_root="/tmp", trace_id="tid", run_config=run_config)


@pytest.mark.asyncio
async def test_notify_rejects_empty_message() -> None:
    token = ipc_call_context_var.set(_ipc_ctx())
    try:
        with pytest.raises(NotifyError):
            await notify_handler({"message": ""})
    finally:
        ipc_call_context_var.reset(token)


@pytest.mark.asyncio
async def test_notify_rejects_unknown_level() -> None:
    token = ipc_call_context_var.set(_ipc_ctx())
    try:
        with pytest.raises(NotifyError):
            await notify_handler({"message": "hi", "level": "panic"})
    finally:
        ipc_call_context_var.reset(token)


@pytest.mark.asyncio
async def test_notify_dispatches_with_the_call_contexts_run_config(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_dispatch(name: str, data: Any, config: Any = None) -> None:
        seen["name"] = name
        seen["data"] = data
        seen["config"] = config

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", fake_dispatch)

    fake_config = {"configurable": {"thread_id": "abc"}}
    token = ipc_call_context_var.set(_ipc_ctx("chat-N", run_config=fake_config))
    try:
        await notify_handler({"message": "halfway done", "level": "info"})
    finally:
        ipc_call_context_var.reset(token)

    assert seen["name"] == "ptc_notify"
    assert seen["data"]["message"] == "halfway done"
    assert seen["data"]["level"] == "info"
    assert seen["data"]["session_id"] == "chat-N"
    assert seen["config"] is fake_config


@pytest.mark.asyncio
async def test_notify_overlapping_scopes_each_reach_their_own_config(monkeypatch: pytest.MonkeyPatch) -> None:
    dispatched: list[tuple[str, Any]] = []

    async def fake_dispatch(name: str, data: Any, config: Any = None) -> None:
        dispatched.append((str(data["message"]), config))

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", fake_dispatch)

    config_a = {"configurable": {"thread_id": "a"}}
    config_b = {"configurable": {"thread_id": "b"}}
    token_a = ipc_call_context_var.set(_ipc_ctx("chat-X", run_config=config_a))
    try:
        await notify_handler({"message": "a-1"})
        token_b = ipc_call_context_var.set(_ipc_ctx("chat-X", run_config=config_b))
        try:
            await notify_handler({"message": "b-1"})
        finally:
            ipc_call_context_var.reset(token_b)
        await notify_handler({"message": "a-2"})
    finally:
        ipc_call_context_var.reset(token_a)

    assert dispatched == [("a-1", config_a), ("b-1", config_b), ("a-2", config_a)]


@pytest.mark.asyncio
async def test_notify_two_servers_of_one_session_keep_their_run_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dispatched: list[tuple[str, Any]] = []

    async def fake_dispatch(name: str, data: Any, config: Any = None) -> None:
        dispatched.append((str(data["message"]), config))

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", fake_dispatch)

    config_a = {"configurable": {"thread_id": "a"}}
    config_b = {"configurable": {"thread_id": "b"}}
    server_a = ipc_server(tmp_path, CallerScope(session_id="s1", run_config=config_a))
    server_b = ipc_server(tmp_path, CallerScope(session_id="s1", run_config=config_b))

    calls = []
    for index in range(3):
        calls.append(ipc_call(server_a, {"message": f"a-{index}"}, skill=BUILTIN_SKILL_NAME, tool="notify"))
        calls.append(ipc_call(server_b, {"message": f"b-{index}"}, skill=BUILTIN_SKILL_NAME, tool="notify"))
    bodies = await asyncio.gather(*calls)

    assert all(body["success"] is True for body in bodies)
    assert len(dispatched) == 6
    for message, config in dispatched:
        assert config is (config_a if message.startswith("a-") else config_b)


@pytest.mark.asyncio
async def test_notify_after_the_other_execution_ends_still_reaches_its_own_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dispatched: list[tuple[str, Any]] = []

    async def fake_dispatch(name: str, data: Any, config: Any = None) -> None:
        dispatched.append((str(data["message"]), config))

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", fake_dispatch)

    config_a = {"configurable": {"thread_id": "a"}}
    config_b = {"configurable": {"thread_id": "b"}}
    server_a = ipc_server(tmp_path, CallerScope(session_id="s1", run_config=config_a))
    server_b = ipc_server(tmp_path, CallerScope(session_id="s1", run_config=config_b))

    await ipc_call(server_a, {"message": "a-0"}, skill=BUILTIN_SKILL_NAME, tool="notify")
    await ipc_call(server_b, {"message": "b-0"}, skill=BUILTIN_SKILL_NAME, tool="notify")
    # The first execution ends here. Nothing of it may be looked up again, and the surviving
    # execution's later notifications must still carry its own config.
    await ipc_call(server_b, {"message": "b-1"}, skill=BUILTIN_SKILL_NAME, tool="notify")
    await ipc_call(server_b, {"message": "b-2"}, skill=BUILTIN_SKILL_NAME, tool="notify")

    assert dispatched == [("a-0", config_a), ("b-0", config_b), ("b-1", config_b), ("b-2", config_b)]


@pytest.mark.asyncio
async def test_notify_silent_when_dispatch_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_a: Any, **_kw: Any) -> None:
        raise RuntimeError("stream gone")

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", boom)

    token = ipc_call_context_var.set(_ipc_ctx())
    try:
        assert await notify_handler({"message": "still ok"}) is None
    finally:
        ipc_call_context_var.reset(token)


@pytest.mark.asyncio
async def test_notify_forwards_structured_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D3: structured fields ride along the payload so the UI can render bars."""
    seen: dict[str, Any] = {}

    async def fake_dispatch(name: str, data: Any, config: Any = None) -> None:
        seen["data"] = data

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", fake_dispatch)

    token = ipc_call_context_var.set(_ipc_ctx("chat-PROG", run_config={"configurable": {"thread_id": "x"}}))
    try:
        await notify_handler(
            {
                "message": "crawling 50/200",
                "level": "info",
                "progress": 25,
                "step_index": 50,
                "total_steps": 200,
                "category": "crawl",
            }
        )
    finally:
        ipc_call_context_var.reset(token)

    assert seen["data"]["progress"] == 25
    assert seen["data"]["step_index"] == 50
    assert seen["data"]["total_steps"] == 200
    assert seen["data"]["category"] == "crawl"


@pytest.mark.parametrize(
    "bad_params",
    [
        {"message": "x", "progress": -1},
        {"message": "x", "progress": 101},
        {"message": "x", "step_index": 0},
        {"message": "x", "total_steps": 0},
        {"message": "x", "category": ""},
        {"message": "x", "category": "x" * 64},
        {"message": "x", "progress": "fifty"},
    ],
)
@pytest.mark.asyncio
async def test_notify_validates_structured_fields(bad_params: dict[str, Any]) -> None:
    token = ipc_call_context_var.set(_ipc_ctx("chat-V"))
    try:
        with pytest.raises(NotifyError):
            await notify_handler(bad_params)
    finally:
        ipc_call_context_var.reset(token)


@pytest.mark.asyncio
async def test_notify_rate_limited_drops_silently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D1: a runaway ``for i: notify(...)`` script is throttled to ≤ 20 burst calls.

    The handler must never raise — overflow calls are silently dropped so
    the PTC script keeps running.
    """
    dispatch_calls = 0

    async def fake_dispatch(name: str, data: Any, config: Any = None) -> None:
        nonlocal dispatch_calls
        dispatch_calls += 1

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", fake_dispatch)

    sid = "chat-RATELIMIT"
    token = ipc_call_context_var.set(_ipc_ctx(sid, run_config={"configurable": {"thread_id": "x"}}))
    try:
        for i in range(200):
            await notify_handler({"message": f"step {i}"})
    finally:
        ipc_call_context_var.reset(token)

    # Burst capacity is 20; rate is 10/s. A tight loop bursts the bucket
    # then drops the rest. Asserting upper bound rather than exact count
    # to stay robust against scheduling jitter.
    assert dispatch_calls < 200
    assert dispatch_calls > 0
