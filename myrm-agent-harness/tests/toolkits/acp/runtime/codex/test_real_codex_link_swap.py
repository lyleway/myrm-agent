"""A real ``codex app-server`` whose workspace changes while the host decides: where it writes and what it refuses.

The host answers an approval request some time after Codex asked, and a process that shares the workspace can swap a
directory for a link to somewhere else in between. These tests do that swap and look at what the answer leads to, so a
change in the host's own check or in what Codex does with an answer fails here and not in a user's chat. The model is
scripted (``FakeResponsesApi``); everything else is real.

Run with ``-m integration``. A Codex that is not installed skips the tests, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names
it. No login and no real model are involved.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.toolkits.acp._brokers import AnsweringBroker, LinkingBroker
from tests.toolkits.acp._fake_model_apis import ToolCall
from tests.toolkits.acp.runtime.codex._real import ended_cleanly, failed_tool_results, scripted_turn

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="the scripted shell commands and the links are POSIX"),
]

# The temp directories are writable by default; excluding them leaves only the workspace as a place to write.
_ONLY_THE_WORKSPACE = "\n[sandbox_workspace_write]\nexclude_tmpdir_env_var = true\nexclude_slash_tmp = true\n"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def elsewhere(tmp_path: Path) -> Path:
    path = tmp_path / "elsewhere"
    path.mkdir()
    return path


def _command(command: str) -> ToolCall:
    return ToolCall("exec_command", {"cmd": command})


def _patch_adding(path: Path) -> ToolCall:
    # Codex takes a patch from the shell as an edit of its own: it announces a file change and asks about it as one.
    return _command(f"apply_patch <<'EOF'\n*** Begin Patch\n*** Add File: {path}\n+hello\n*** End Patch\nEOF")


async def test_an_allowed_patch_is_applied_in_the_directory_it_named(tmp_path: Path, workspace: Path) -> None:
    directory = workspace / "sub"
    directory.mkdir()
    broker = AnsweringBroker(True)

    events, _ = await scripted_turn(tmp_path, workspace, [_patch_adding(directory / "made.txt")], broker=broker)

    assert ended_cleanly(events)
    assert len(broker.asked) == 1
    assert (directory / "made.txt").read_text() == "hello\n"
    assert failed_tool_results(events) == []


async def test_a_patch_allowed_after_its_directory_became_a_link_to_elsewhere_is_not_applied(
    tmp_path: Path, workspace: Path, elsewhere: Path
) -> None:
    # Codex 0.173.0 writes where the path leads when it writes: a macOS build fails that write, a Linux build makes it.
    # So the host takes its allow back when the files named moved while it was deciding.
    directory = workspace / "sub"
    directory.mkdir()
    asked = AnsweringBroker(True)
    broker = LinkingBroker(asked, directory, elsewhere)

    events, _ = await scripted_turn(tmp_path, workspace, [_patch_adding(directory / "made.txt")], broker=broker)

    assert ended_cleanly(events)
    assert len(asked.asked) == 1
    assert list(elsewhere.iterdir()) == []
    assert len(failed_tool_results(events)) == 1


async def test_a_safe_agent_cannot_make_the_link_itself(tmp_path: Path, workspace: Path, elsewhere: Path) -> None:
    # Its sandbox is read-only, so there is no command that makes a link and asks nobody.
    link = workspace / "sub"
    broker = AnsweringBroker(True)

    events, api = await scripted_turn(tmp_path, workspace, [_command(f"ln -s {elsewhere} {link}")], broker=broker)

    assert ended_cleanly(events)
    assert not link.is_symlink()
    assert broker.asked == []
    assert "code 1" in api.tool_results[0]


async def test_allow_all_writes_through_a_link_inside_its_roots_and_not_through_one_to_elsewhere(
    tmp_path: Path, workspace: Path, elsewhere: Path
) -> None:
    inside = workspace / "inside"
    inside.mkdir()
    calls = [
        _command(f"ln -s {inside} {workspace}/to_inside && echo yes > {workspace}/to_inside/in.txt"),
        _command(f"ln -s {elsewhere} {workspace}/to_elsewhere && echo no > {workspace}/to_elsewhere/out.txt"),
    ]

    events, _ = await scripted_turn(tmp_path, workspace, calls, mode="allow_all", config=_ONLY_THE_WORKSPACE)

    assert ended_cleanly(events)
    assert (inside / "in.txt").read_text().strip() == "yes"
    assert list(elsewhere.iterdir()) == []
