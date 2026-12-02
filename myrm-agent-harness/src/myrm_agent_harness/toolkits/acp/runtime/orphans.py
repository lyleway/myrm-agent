"""Agents that outlive the host that started them, and the sweep that ends them.

A host that is killed (SIGKILL, the out-of-memory killer, a power cut) runs no cleanup, so what it started keeps running
with nobody to stop it: a CLI finishes its turn into the void, and a command the agent started runs on. Every agent is
started with ``MYRM_AGENT_HOST`` in its environment, which names the host that started it, and whatever the agent starts
inherits it. ``reap_orphaned_agents``, run when a host starts, ends the processes that carry the marker of a host that
no longer exists, and the whole session of such a process that leads one (a descendant that cleaned its environment is
in it too). Only processes of the same user and the same pid namespace are looked at, a host that cannot be read counts
as alive, and nothing is read of another process's environment but this one variable.

[INPUT]
- psutil (POS: process table access: lists the pids, reads a process's environment, status and start time, and signals it)
- toolkits.acp.runtime.process_session::same_start, session_left_by, start_stamp_of (POS: What an agent's session still holds after the agent itself has exited)
- utils.os_compat::IS_WIN (POS: Unified abstractions for POSIX/Windows differences (file locks, process groups))

[OUTPUT]
- HOST_ENV: the environment variable that names the host an agent was started by
- host_marker: the value of that variable for the calling process
- reap_orphaned_agents: end what hosts that no longer exist left running; returns how many processes it ended

[POS]
Closes the gap a graceful stop cannot: ``ManagedProcess`` and the ACP stop ladder end an agent only while its host
lives. ``build_safe_env`` stamps every agent with ``host_marker()``, and a host calls ``reap_orphaned_agents`` once when
it starts. Windows is not covered: no marker is written there and nothing is swept.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass

import psutil

from myrm_agent_harness.toolkits.acp.runtime.process_session import same_start, session_left_by, start_stamp_of
from myrm_agent_harness.utils.os_compat import IS_WIN

logger = logging.getLogger(__name__)

HOST_ENV = "MYRM_AGENT_HOST"
_MARKER_FIELDS = 3
# What ignores a SIGTERM is killed after this long; the sweep runs off the event loop, so waiting costs nothing there.
_GRACE_SECONDS = 3.0
_POLL_SECONDS = 0.1


@dataclass(frozen=True, slots=True)
class _Host:
    namespace: str
    pid: int
    stamp: float


def _namespace() -> str:
    """The pid namespace of this process: a pid that comes from another namespace (a container) names another process here."""
    try:
        return os.readlink("/proc/self/ns/pid").removeprefix("pid:[").removesuffix("]")
    except OSError:
        return "0"


def host_marker() -> str | None:
    """This process as the host of the agents it starts (``namespace:pid:start stamp``); ``None`` where that cannot be read."""
    stamp = start_stamp_of(os.getpid())
    return None if stamp is None else f"{_namespace()}:{os.getpid()}:{stamp:.3f}"


def _parse(marker: str) -> _Host | None:
    fields = marker.split(":")
    if len(fields) != _MARKER_FIELDS:
        return None
    try:
        return _Host(namespace=fields[0], pid=int(fields[1]), stamp=float(fields[2]))
    except ValueError:
        return None


def _host_alive(host: _Host) -> bool:
    """Whether the process that wrote the marker still runs; one that cannot be read counts as running."""
    try:
        process = psutil.Process(host.pid)
        return process.status() != psutil.STATUS_ZOMBIE and same_start(process, host.stamp)
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError, SystemError):
        return True


def _left_by_dead_host(pid: int, namespace: str) -> psutil.Process | None:
    """The process ``pid`` when it carries the marker of a host of this namespace that no longer exists."""
    try:
        process = psutil.Process(pid)
        marker = process.environ().get(HOST_ENV)
    except (psutil.Error, OSError, SystemError):
        return None
    host = _parse(marker) if marker else None
    if host is None or host.namespace != namespace or _host_alive(host):
        return None
    return process


def _leads_session(pid: int) -> bool:
    try:
        return os.getsid(pid) == pid
    except OSError:
        return False


def _running(process: psutil.Process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except (psutil.Error, OSError, SystemError):
        return False


def _signal(process: psutil.Process, send: Callable[[], None]) -> None:
    """Send a signal; a process that is gone, or whose pid another process took (psutil checks), is not an error."""
    try:
        send()
    except psutil.Error:
        pass
    except (OSError, SystemError):
        logger.warning("orphaned_agent_signal_failed pid=%d", process.pid, exc_info=True)


def _end(processes: list[psutil.Process]) -> None:
    for process in processes:
        logger.warning("orphaned_agent_ended pid=%d", process.pid)
        _signal(process, process.terminate)
    deadline = time.monotonic() + _GRACE_SECONDS
    while time.monotonic() < deadline and any(_running(process) for process in processes):
        time.sleep(_POLL_SECONDS)
    for process in processes:
        if _running(process):
            _signal(process, process.kill)


def reap_orphaned_agents() -> int:
    """End what hosts that no longer exist left running; returns how many processes that was.

    Blocking: it walks the process table and waits for what it signalled, so a host runs it off its event loop.
    """
    if IS_WIN:
        return 0
    namespace = _namespace()
    try:
        # Never this process or what started it, whatever its environment says.
        protected = {os.getpid(), *(parent.pid for parent in psutil.Process().parents())}
        pids = psutil.pids()
    except (psutil.Error, OSError, SystemError):
        logger.warning("orphaned_agents_unlisted", exc_info=True)
        return 0
    orphans: dict[int, psutil.Process] = {}
    for pid in pids:
        process = None if pid in protected else _left_by_dead_host(pid, namespace)
        if process is not None:
            orphans[pid] = process
    for pid in tuple(orphans):
        if _leads_session(pid):
            for member in session_left_by(pid, start_stamp_of(pid)):
                if member.pid not in protected:
                    orphans.setdefault(member.pid, member)
    _end(list(orphans.values()))
    return len(orphans)
