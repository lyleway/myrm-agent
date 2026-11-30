"""Tests for the hooks that report an action to the execution interceptor.

The interceptor is told about every shell command the agent issues, not only the ones a command line shows to change
files: whether a command changes files is the host's judgement, and a line cannot tell (``python build.py``,
``make clean``, ``./deploy.sh``).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from myrm_agent_harness.toolkits.code_execution.interceptor import (
    ActionPayload,
    set_execution_interceptor,
    trigger_action_hook,
    trigger_bash_action_hook,
)


class _RecordingInterceptor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, ActionPayload]] = []

    async def before_action(self, workspace_path: str, action_type: str, payload: ActionPayload) -> None:
        self.calls.append((workspace_path, action_type, payload))


class _FailingInterceptor:
    async def before_action(self, workspace_path: str, action_type: str, payload: ActionPayload) -> None:
        raise RuntimeError("the host's interceptor is broken")


@pytest.fixture
def interceptor() -> Iterator[_RecordingInterceptor]:
    recorder = _RecordingInterceptor()
    set_execution_interceptor(recorder)
    yield recorder
    set_execution_interceptor(None)


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["ls -la", "git status", "grep -r docker .", "python build.py", "rm -rf build"])
async def test_every_command_is_reported_with_the_text_the_agent_issued(
    interceptor: _RecordingInterceptor, command: str
) -> None:
    await trigger_bash_action_hook("/ws", command, "chat-1")

    assert interceptor.calls == [("/ws", "bash", {"command": command, "session_id": "chat-1", "external_effects": []})]


@pytest.mark.asyncio
async def test_a_command_with_an_external_effect_carries_its_category(interceptor: _RecordingInterceptor) -> None:
    await trigger_bash_action_hook("/ws", "docker run -d postgres", "chat-1")

    assert interceptor.calls[0][2]["external_effects"] == ["container_cloud"]


@pytest.mark.asyncio
async def test_a_command_that_changes_files_and_reaches_outside_carries_the_effect(
    interceptor: _RecordingInterceptor,
) -> None:
    await trigger_bash_action_hook("/ws", "rm -rf dist && git push origin main", "chat-1")

    assert interceptor.calls[0][2]["external_effects"] == ["publish"]


@pytest.mark.asyncio
async def test_a_python_run_is_reported_as_it_is_given(interceptor: _RecordingInterceptor) -> None:
    await trigger_action_hook("/ws", "python", {"session_id": "chat-1"})

    assert interceptor.calls == [("/ws", "python", {"session_id": "chat-1"})]


@pytest.mark.asyncio
async def test_without_interceptor_nothing_happens() -> None:
    set_execution_interceptor(None)

    await trigger_bash_action_hook("/ws", "rm -rf build", None)


@pytest.mark.asyncio
async def test_an_interceptor_that_fails_never_blocks_the_action() -> None:
    set_execution_interceptor(_FailingInterceptor())
    try:
        await trigger_bash_action_hook("/ws", "rm -rf build", "chat-1")
    finally:
        set_execution_interceptor(None)
