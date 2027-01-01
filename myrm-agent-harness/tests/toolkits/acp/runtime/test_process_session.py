"""What an agent that exited by itself left running in its session is ended with the close, and nothing else is.

An agent that crashes or ends a one-shot turn leaves what it started behind, and nothing the host knows is its parent
any more. Every such process still belongs to the session the agent led, in whichever process group (Codex starts each
MCP server in a group of its own), so the close lists that session and ends it like any other stray. A process that
started a session of its own is out of reach, and a different process that holds the agent's pid is left alone.
"""

from __future__ import annotations

import asyncio
import errno
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from unittest.mock import Mock

import psutil
import pytest

from myrm_agent_harness.toolkits.acp.runtime import process as process_module
from myrm_agent_harness.toolkits.acp.runtime.process import spawn_managed_process
from myrm_agent_harness.toolkits.acp.runtime.process_session import session_left_by, start_stamp_of

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="sessions are POSIX")


async def _gone(pid: int) -> bool:
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        await asyncio.sleep(0.05)
    return False


def _agent_code(tmp_path: Path, *, deaf: bool, own_group: bool) -> str:
    """The program of an agent that starts a child, writes the child's pid and exits at once.

    The child stays in the agent's process group, or leads one of its own as Codex's MCP servers do. A ``deaf`` agent
    ignores SIGTERM, which a process started from it ignores as well.
    """
    ignore_sigterm = "signal.signal(signal.SIGTERM, signal.SIG_IGN)" if deaf else ""
    return f"""
import signal, subprocess
{ignore_sigterm}
child = subprocess.Popen(["sleep", "60"], process_group={0 if own_group else None})
open({str(tmp_path / "pids")!r}, "w").write(str(child.pid))
print("ready", flush=True)
"""


@pytest.mark.parametrize("own_group", [False, True], ids=["in_the_agents_group", "in_a_group_of_its_own"])
@pytest.mark.parametrize("deaf", [False, True], ids=["obeys_sigterm", "ignores_sigterm"])
async def test_what_an_agent_leaves_running_when_it_exits_by_itself_is_ended_with_the_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deaf: bool, own_group: bool
) -> None:
    monkeypatch.setattr(process_module, "_TERMINATE_GRACE_SECONDS", 1.0)
    code = _agent_code(tmp_path, deaf=deaf, own_group=own_group)
    started: list[psutil.Process] = []
    try:
        async with spawn_managed_process(
            [sys.executable, "-c", code], env=dict(os.environ), cwd=str(tmp_path)
        ) as agent:
            async for _ in agent.lines():
                break
            child = int((tmp_path / "pids").read_text())
            started = [psutil.Process(child)]

            assert await agent.wait() == 0  # it left by itself: nothing stopped it and its input never ended
            assert started[0].is_running()
            assert os.getsid(child) != os.getsid(0)  # in the session the agent led, which outlives it

        assert not agent.killed_by_us
        assert await _gone(child)
    finally:
        for process in started:
            with suppress(psutil.Error):
                process.kill()


@pytest.mark.parametrize(
    "failure",
    [
        OSError(errno.EMFILE, "Too many open files"),  # psutil reads /proc/<pid>/stat of every process on Linux
        SystemError("returned a result with an exception set"),  # psutil on macOS, a process reaped mid-read
    ],
    ids=["os_error", "system_error"],
)
async def test_a_listing_of_the_session_that_fails_costs_what_it_left_and_never_the_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    code = _agent_code(tmp_path, deaf=False, own_group=False)
    started: list[psutil.Process] = []
    try:
        async with spawn_managed_process(
            [sys.executable, "-c", code], env=dict(os.environ), cwd=str(tmp_path)
        ) as agent:
            async for _ in agent.lines():
                break
            started = [psutil.Process(int((tmp_path / "pids").read_text()))]
            assert await agent.wait() == 0

            with monkeypatch.context() as patched:
                patched.setattr(psutil, "pids", Mock(side_effect=failure))
                await agent.close()

            assert started[0].is_running()  # it was not listed, so it was not ended; the close itself went through
    finally:
        for process in started:
            with suppress(psutil.Error):
                process.kill()


@contextmanager
def _leader(code: str = "import time; time.sleep(60)") -> Iterator[subprocess.Popen[bytes]]:
    """A process that leads a session of its own, as a spawned agent does; its session is killed on the way out."""
    leader = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    try:
        yield leader
    finally:
        for process in session_left_by(leader.pid, start_stamp_of(leader.pid)):
            with suppress(psutil.Error):
                process.kill()
        leader.kill()
        leader.wait()


def test_the_leader_and_what_it_started_are_listed_while_the_leader_is_the_process_that_was_recorded() -> None:
    with _leader(
        "import subprocess, time; subprocess.Popen(['sleep', '60'], process_group=0); time.sleep(60)"
    ) as leader:
        stamp = start_stamp_of(leader.pid)

        def names_beside_the_leader() -> list[str]:
            # A forked child is named after its parent until it runs ``sleep``, so the count alone is not the signal.
            names = []
            for member in session_left_by(leader.pid, stamp):
                with suppress(psutil.Error):
                    if member.pid != leader.pid:
                        names.append(member.name())
            return sorted(names)

        deadline = time.monotonic() + 10
        while names_beside_the_leader() != ["sleep"] and time.monotonic() < deadline:
            time.sleep(0.02)

        assert leader.pid in {member.pid for member in session_left_by(leader.pid, stamp)}
        assert names_beside_the_leader() == ["sleep"]


def test_nothing_is_listed_while_another_process_holds_the_leaders_pid() -> None:
    with _leader() as leader:
        stamp = start_stamp_of(leader.pid)
        assert stamp is not None

        assert (
            session_left_by(leader.pid, stamp - 3600) == []
        )  # started at another time: not the agent that was recorded
        assert session_left_by(leader.pid, None) == []  # no record of the agent: whoever holds its pid is not trusted


def test_a_process_that_outlives_its_leader_is_listed_whatever_the_recorded_stamp() -> None:
    with _leader("import subprocess; subprocess.Popen(['sleep', '60'], process_group=0)") as leader:
        stamp = start_stamp_of(leader.pid)
        leader.wait()  # nobody holds the leader's pid now, and its session lives on in what it started

        members = session_left_by(leader.pid, stamp)
        assert [member.name() for member in members] == ["sleep"]
        assert [member.pid for member in session_left_by(leader.pid, None)] == [members[0].pid]


def test_a_process_that_started_a_session_of_its_own_is_out_of_reach(tmp_path: Path) -> None:
    pids = tmp_path / "pids"
    code = f"import subprocess; open({str(pids)!r}, 'w').write(str(subprocess.Popen(['sleep', '60'], start_new_session=True).pid))"
    with _leader(code) as leader:
        stamp = start_stamp_of(leader.pid)
        leader.wait()
        deserter = psutil.Process(int(pids.read_text()))
        try:
            assert session_left_by(leader.pid, stamp) == []
            assert deserter.is_running()
        finally:
            deserter.kill()


def test_a_process_that_has_ended_but_was_not_reaped_is_not_listed() -> None:
    # The leader's child ends before the leader moves on and nothing waits for it, so it stays a zombie of the session.
    # The leader keeps the handle, since dropping it lets Popen.__del__ reap the ended child before it is listed.
    code = (
        "import os, subprocess, time; child = subprocess.Popen(['true']); "
        "os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT); time.sleep(60)"
    )
    with _leader(code) as leader:
        stamp = start_stamp_of(leader.pid)
        deadline = time.monotonic() + 10
        states: list[str] = []
        while psutil.STATUS_ZOMBIE not in states and time.monotonic() < deadline:
            states = [child.status() for child in psutil.Process(leader.pid).children()]
            time.sleep(0.02)
        assert psutil.STATUS_ZOMBIE in states

        assert [member.pid for member in session_left_by(leader.pid, stamp)] == [leader.pid]
