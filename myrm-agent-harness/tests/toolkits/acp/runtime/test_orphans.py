"""The sweep that ends the agents a killed host left running, and only those.

Every agent starts with ``MYRM_AGENT_HOST``, which names the host that started it. A host that is killed runs no
cleanup, so the agent and what it started go on; the next host finds them by the marker of a host that no longer exists.
A marker of a host that still runs, a pid another process has taken over, another pid namespace or no marker at all is
left alone.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from unittest.mock import Mock

import psutil
import pytest

import myrm_agent_harness
from myrm_agent_harness.toolkits.acp.runtime import orphans
from myrm_agent_harness.toolkits.acp.runtime._base import build_safe_env
from myrm_agent_harness.toolkits.acp.runtime.orphans import HOST_ENV, host_marker, reap_orphaned_agents
from myrm_agent_harness.toolkits.acp.runtime.process_session import start_stamp_of
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="sessions are POSIX")

_ENDED_WITHIN_SECONDS = 15
# Not ``sleep``: macOS does not show the environment of its own system binaries, and an agent is never one.
_IDLE = "import time; time.sleep(60)"


def _own_marker() -> str:
    marker = host_marker()
    assert marker is not None
    return marker


def _marker(pid: int, stamp: float, namespace: str | None = None) -> str:
    return f"{namespace or _own_marker().split(':')[0]}:{pid}:{stamp:.3f}"


@pytest.fixture
def started() -> Iterator[list[subprocess.Popen[bytes]]]:
    """The processes a test started; their sessions are killed afterwards so nothing sleeps on for a minute."""
    processes: list[subprocess.Popen[bytes]] = []
    yield processes
    for process in processes:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.kill()
        process.wait()


def _agent(started: list[subprocess.Popen[bytes]], marker: str | None, code: str = "") -> subprocess.Popen[bytes]:
    """A process that leads a session of its own, as a spawned agent does, with ``marker`` in its environment."""
    env = {key: value for key, value in os.environ.items() if key != HOST_ENV}
    if marker is not None:
        env[HOST_ENV] = marker
    argv = [sys.executable, "-c", code or _IDLE]
    process = subprocess.Popen(argv, env=env, start_new_session=True)
    started.append(process)
    return process


def _dead_host() -> tuple[int, float]:
    """The pid and start stamp of a host that has ended."""
    host = subprocess.Popen(["sleep", "60"])
    stamp = start_stamp_of(host.pid)
    assert stamp is not None
    host.kill()
    host.wait()
    return host.pid, stamp


# A server in miniature: it starts an agent the way the runtimes do (``build_safe_env`` stamps it) and is then killed.
_HOST = """
import asyncio, os, sys
import psutil
from myrm_agent_harness.toolkits.acp.runtime._base import build_safe_env
from myrm_agent_harness.toolkits.acp.runtime.process import spawn_managed_process
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig


async def main():
    env = build_safe_env(RuntimeConfig(backend_type="cli", command=sys.executable))
    async with spawn_managed_process([sys.executable, "-c", sys.argv[1]], env=env, cwd=sys.argv[2], interactive=True):
        print(psutil.Process().children()[0].pid, flush=True)
        await asyncio.sleep(600)


asyncio.run(main())
"""


def _running(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _all_gone(pids: list[int]) -> bool:
    deadline = time.monotonic() + _ENDED_WITHIN_SECONDS
    while any(_running(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not any(_running(pid) for pid in pids)


def _ended(process: subprocess.Popen[bytes]) -> bool:
    try:
        process.wait(timeout=_ENDED_WITHIN_SECONDS)
    except subprocess.TimeoutExpired:
        return False
    return True


def test_the_marker_names_the_calling_process_and_cannot_be_set_by_the_configuration() -> None:
    config = RuntimeConfig(backend_type="cli", command="claude", env={HOST_ENV: "forged"})

    env = build_safe_env(config)

    _, pid, stamp = env[HOST_ENV].split(":")
    assert env[HOST_ENV] == host_marker()
    assert int(pid) == os.getpid()
    assert abs(float(stamp) - (start_stamp_of(os.getpid()) or 0.0)) < 1.0


def test_an_agent_of_a_host_that_no_longer_exists_is_ended(started: list[subprocess.Popen[bytes]]) -> None:
    pid, stamp = _dead_host()
    orphan = _agent(started, _marker(pid, stamp))

    assert reap_orphaned_agents() >= 1

    assert _ended(orphan)


def test_an_agent_of_a_host_that_still_runs_is_left_alone(started: list[subprocess.Popen[bytes]]) -> None:
    bystander = _agent(started, _own_marker())

    reap_orphaned_agents()

    assert bystander.poll() is None


@pytest.mark.parametrize("marker", [None, "", "garbage", "1:2", "a:b:c", "0:1:2:3"], ids=lambda m: repr(m))
def test_a_process_without_a_readable_marker_is_left_alone(
    started: list[subprocess.Popen[bytes]], marker: str | None
) -> None:
    bystander = _agent(started, marker)

    reap_orphaned_agents()

    assert bystander.poll() is None


def test_an_agent_whose_hosts_pid_belongs_to_another_process_now_is_ended(
    started: list[subprocess.Popen[bytes]],
) -> None:
    taker = _agent(started, None)  # holds a pid, as a process that took over the dead host's pid would
    stamp = start_stamp_of(taker.pid)
    assert stamp is not None
    orphan = _agent(started, _marker(taker.pid, stamp - 3600))

    reap_orphaned_agents()

    assert _ended(orphan)
    assert taker.poll() is None


def test_an_agent_of_a_host_in_another_pid_namespace_is_left_alone(started: list[subprocess.Popen[bytes]]) -> None:
    pid, stamp = _dead_host()  # a pid that names no process here, in a namespace that is not this one
    bystander = _agent(started, _marker(pid, stamp, namespace="not-this-namespace"))

    reap_orphaned_agents()

    assert bystander.poll() is None


def test_a_host_that_ended_but_was_not_reaped_counts_as_ended(started: list[subprocess.Popen[bytes]]) -> None:
    host = subprocess.Popen(["sleep", "1"])
    stamp = start_stamp_of(host.pid)
    assert stamp is not None
    deadline = time.monotonic() + 10
    while psutil.Process(host.pid).status() != psutil.STATUS_ZOMBIE and time.monotonic() < deadline:
        time.sleep(0.05)
    orphan = _agent(started, _marker(host.pid, stamp))
    try:
        reap_orphaned_agents()

        assert _ended(orphan)
    finally:
        host.wait()


def test_a_host_that_cannot_be_read_counts_as_running(monkeypatch: pytest.MonkeyPatch) -> None:
    host = orphans._Host(namespace="0", pid=1, stamp=1.0)
    with monkeypatch.context() as patched:
        patched.setattr(psutil, "Process", Mock(side_effect=psutil.AccessDenied(1)))

        assert orphans._host_alive(host) is True


def test_a_descendant_that_cleaned_its_environment_is_ended_with_the_session_it_is_in(
    tmp_path: Path, started: list[subprocess.Popen[bytes]]
) -> None:
    pid, stamp = _dead_host()
    pids = tmp_path / "child.pid"
    code = (
        "import subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', {_IDLE!r}], env={{}})\n"
        f"open({str(pids)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    orphan = _agent(started, _marker(pid, stamp), code)
    deadline = time.monotonic() + 10
    while not pids.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    child = psutil.Process(int(pids.read_text()))
    assert HOST_ENV not in child.environ()

    reap_orphaned_agents()

    assert _ended(orphan)
    child.wait(timeout=_ENDED_WITHIN_SECONDS)  # raises when it is still running


def test_the_sweep_never_ends_the_process_that_runs_it_or_what_started_it() -> None:
    pid, stamp = _dead_host()  # the sweep and its parent both carry the marker of a host that is gone
    root = str(Path(myrm_agent_harness.__file__).parent.parent)
    env = {**os.environ, "PYTHONPATH": root, HOST_ENV: _marker(pid, stamp)}
    sweep = "from myrm_agent_harness.toolkits.acp.runtime.orphans import reap_orphaned_agents as reap; print(reap())"
    parent = (
        "import subprocess, sys\n"
        f"done = subprocess.run([sys.executable, '-c', {sweep!r}], capture_output=True, text=True, timeout=60)\n"
        "print(done.returncode, done.stdout.strip())\n"
    )

    done = subprocess.run([sys.executable, "-c", parent], env=env, capture_output=True, text=True, timeout=90)

    assert done.returncode == 0, done.stderr
    returncode, ended = done.stdout.split()
    assert returncode == "0"
    assert ended.isdigit()


def test_what_a_killed_host_left_running_is_ended_by_the_next_sweep(tmp_path: Path) -> None:
    pids = tmp_path / "child.pid"
    agent_code = (
        "import subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', {_IDLE!r}])\n"
        f"open({str(pids)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(600)\n"  # an agent that does not leave when its input ends, as one in the middle of a turn
    )
    root = str(Path(myrm_agent_harness.__file__).parent.parent)
    host = subprocess.Popen(
        [sys.executable, "-c", _HOST, agent_code, str(tmp_path)],
        env={**os.environ, "PYTHONPATH": root},
        stdout=subprocess.PIPE,
        text=True,
    )
    assert host.stdout is not None
    agent = int(host.stdout.readline())
    deadline = time.monotonic() + 10
    while not pids.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    child = int(pids.read_text())
    try:
        host.kill()
        host.wait()
        time.sleep(1)
        assert _running(agent)
        assert _running(child)

        assert reap_orphaned_agents() >= 1

        assert _all_gone([agent, child])
    finally:
        for pid in (agent, child):
            with suppress(psutil.Error):
                psutil.Process(pid).kill()
