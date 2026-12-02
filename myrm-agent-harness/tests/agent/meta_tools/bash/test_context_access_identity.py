"""A context read through bash is recorded under the chat id, the key every other writer of the access tracker uses."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.meta_tools.bash._tool.helpers import track_context_access_in_command
from myrm_agent_harness.runtime.context.file_access_tracker import get_file_access_tracker, reset_tracker
from myrm_agent_harness.runtime.paths.execution_paths import PERSISTENT_ROOT_ENV


@pytest.fixture
async def persistent_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Path]:
    """A persistent root of its own, with the shared access tracker rebuilt inside it."""
    monkeypatch.setenv(PERSISTENT_ROOT_ENV, str(tmp_path))
    await reset_tracker()
    yield tmp_path
    await reset_tracker()


async def test_the_runtime_session_key_is_recorded_as_its_chat_id(persistent_root: Path) -> None:
    """The tool is handed ``chat_<id>``; recording that would leave rows no chat id ever reaches."""
    read = f"{persistent_root}/.context/abc/evicted/out.txt"

    await track_context_access_in_command(f"cat {read}", "chat_abc")

    tracker = await get_file_access_tracker()
    assert [path for path, _, _ in await tracker.get_session_files("abc")] == [read]
    assert await tracker.get_session_files("chat_abc") == []


async def test_a_session_key_without_the_chat_prefix_is_recorded_as_given(persistent_root: Path) -> None:
    read = f"{persistent_root}/.context/cron-job/evicted/out.txt"

    await track_context_access_in_command(f"cat {read}", "cron-job")

    tracker = await get_file_access_tracker()
    assert len(await tracker.get_session_files("cron-job")) == 1
