"""A stand-in pool whose turns are scripted event by event, to show what the delegation tool does when a turn ends."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping, Sequence
from typing import Unpack

from myrm_agent_harness.toolkits.acp.types import (
    AcpError,
    AcpErrorCode,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    create_event,
)
from tests.toolkits.acp._fake_backends import DelegationTurnOptions

# One event of a scripted turn: its type and the data it carries.
Step = tuple[RuntimeEventType, Mapping[str, object]]

FINISH: Step = (RuntimeEventType.DONE, {"stop_reason": "end_turn"})


def says(text: str) -> Step:
    return (RuntimeEventType.TEXT_DELTA, {"content": text})


def calls(tool_name: str = "bash") -> Step:
    return (RuntimeEventType.TOOL_START, {"tool_name": tool_name})


def fails(code: AcpErrorCode, message: str, *, retryable: bool) -> Step:
    return (RuntimeEventType.ERROR, {"error": AcpError(code=code, message=message, retryable=retryable)})


class ScriptedPool:
    """A pool with one agent, ``claude``: the nth start of a turn plays the nth script and every start after the last
    script plays that one again. ``starts`` counts the turns started."""

    def __init__(self, *scripts: Sequence[Step], max_response_chars: int = 50_000) -> None:
        self._scripts = scripts
        self._config = RuntimeConfig(backend_type="cli", command="claude", max_response_chars=max_response_chars)
        self.starts = 0

    @property
    def available_backends(self) -> list[str]:
        return ["claude"]

    def get_config(self, name: str) -> RuntimeConfig:
        return self._config

    async def run_turn(
        self,
        name: str,
        prompt: str,
        session_id: str,
        *,
        workspace: str,
        **options: Unpack[DelegationTurnOptions],
    ) -> AsyncGenerator[RuntimeEvent]:
        script = self._scripts[min(self.starts, len(self._scripts) - 1)]
        self.starts += 1
        for event_type, data in script:
            yield create_event(event_type, session_id, **data)

    async def cancel(self, name: str, session_id: str) -> None:
        return None
