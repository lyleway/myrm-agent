"""What a caller of RuntimePool.run_turn gets back and what the backend is handed."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.acp.context_brief import BriefTurn
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import (
    BackendCapabilities,
    BackendInfo,
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEventType,
    create_event,
)
from tests.toolkits.acp.host_paths import absolute

_WORKSPACE = absolute("tmp", "ws")


class TestRuntimePoolRunTurnStream:
    """What a caller of RuntimePool.run_turn gets back and what the backend is handed."""

    @pytest.mark.asyncio
    async def test_run_turn_yields_the_backends_events(self) -> None:
        pool = RuntimePool()
        pool.register("test", RuntimeConfig(backend_type="cli", command="echo"))

        class _SimpleBackend:
            @property
            def name(self) -> str:
                return "test"

            @property
            def capabilities(self):
                return BackendCapabilities()

            @property
            def is_alive(self) -> bool:
                return True

            async def run_turn(
                self, prompt, session_id, *, mcp_servers=None, images=None, roots=None, permissions=None, history=None
            ):
                yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="hi")
                yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

            async def cancel(self, session_id):
                pass

            async def resume(self, session_id):
                return False

            async def get_info(self) -> BackendInfo:
                return BackendInfo(name="test")

            async def close(self) -> None:
                pass

        pool._backends[("test", _WORKSPACE)] = _SimpleBackend()
        events = [e async for e in pool.run_turn("test", "task", "s-1", workspace=_WORKSPACE)]
        assert len(events) == 2

    @pytest.mark.asyncio
    async def test_run_turn_hands_the_turns_permission_broker_to_the_backend(self) -> None:
        pool = RuntimePool()
        pool.register("test", RuntimeConfig(backend_type="cli", command="echo"))
        received: list[object] = []

        class _Broker:
            async def decide(self, request: PermissionRequest) -> PermissionVerdict:
                return PermissionVerdict(allowed=True)

        class _RecordingBackend:
            capabilities = BackendCapabilities()
            is_alive = True

            async def run_turn(
                self, prompt, session_id, *, mcp_servers=None, images=None, roots=None, permissions=None, history=None
            ):
                received.append(permissions)
                yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool._backends[("test", _WORKSPACE)] = _RecordingBackend()
        broker = _Broker()

        _ = [e async for e in pool.run_turn("test", "task", "s-1", workspace=_WORKSPACE, permissions=broker)]
        _ = [e async for e in pool.run_turn("test", "task", "s-2", workspace=_WORKSPACE)]

        assert received == [broker, None]

    @pytest.mark.asyncio
    async def test_run_turn_hands_the_turns_history_provider_to_the_backend_unasked(self) -> None:
        pool = RuntimePool()
        pool.register("test", RuntimeConfig(backend_type="cli", command="echo"))
        received: list[object] = []
        asked: list[str] = []

        def history() -> list[BriefTurn]:
            asked.append("asked")
            return []

        class _RecordingBackend:
            capabilities = BackendCapabilities()
            is_alive = True

            async def run_turn(
                self, prompt, session_id, *, mcp_servers=None, images=None, roots=None, permissions=None, history=None
            ):
                received.append(history)
                yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool._backends[("test", _WORKSPACE)] = _RecordingBackend()

        _ = [e async for e in pool.run_turn("test", "task", "s-1", workspace=_WORKSPACE, history=history)]
        _ = [e async for e in pool.run_turn("test", "task", "s-2", workspace=_WORKSPACE)]

        # Only the runtime decides whether a session starts fresh, so the pool never calls the provider itself.
        assert received == [history, None]
        assert asked == []
