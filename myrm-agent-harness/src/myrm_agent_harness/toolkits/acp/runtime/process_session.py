"""What an agent's session still holds after the agent itself has exited.

A spawned agent leads a session of its own, and every process it starts belongs to that session, in whichever process
group, unless that process starts a session of its own. The session outlives the agent for as long as one of them runs,
and once the agent is gone nothing the host knows is their parent any more, so what the session still holds is what the
agent left running: Codex gives each MCP server a process group of its own, and a background command stays in the group
the agent led. A different process that holds the agent's pid and leads a session of its own is told from the agent by
its start stamp (``utils.process_start``: a start time that a system clock step does not move), and nothing in that
session is listed.

[INPUT]
- psutil (POS: process table access: lists the pids, and reads a process's status and start time)
- utils.os_compat::IS_WIN (POS: Unified abstractions for POSIX/Windows differences (file locks, process groups))
- utils.process_start::start_stamp (POS: A process's start time that stays comparable across system clock adjustments)

[OUTPUT]
- start_stamp_of: a process's start stamp, read when the agent is started
- same_start: whether a process still has the start stamp that was read of it, so its pid has not gone to another process
- session_left_by: the live processes of the session a leader that has exited led

[POS]
Lets ``ManagedProcess.close`` end what an agent that exited by itself left running. A process that started a session of
its own has left the agent's, and Windows names no session after a pid, so neither is listed.
"""

from __future__ import annotations

import logging
import os

import psutil

from myrm_agent_harness.utils.os_compat import IS_WIN
from myrm_agent_harness.utils.process_start import start_stamp

logger = logging.getLogger(__name__)

# One process reports the same start stamp on every read; the slack absorbs clock-tick rounding.
_SAME_PROCESS_SECONDS = 1.0


def start_stamp_of(pid: int) -> float | None:
    """The start stamp of process ``pid``, or ``None`` when it cannot be read (or on Windows, which names no session)."""
    if IS_WIN:
        return None
    try:
        return start_stamp(psutil.Process(pid))
    except (psutil.Error, OSError):
        return None


def same_start(process: psutil.Process, stamp: float | None) -> bool:
    """Whether ``process`` started when ``stamp`` says, which a different process holding the same pid did not."""
    return stamp is not None and abs(start_stamp(process) - stamp) <= _SAME_PROCESS_SECONDS


def session_left_by(pid: int, stamp: float | None) -> list[psutil.Process]:
    """The live processes of the session led by ``pid``, an agent that has exited and had start stamp ``stamp``.

    Empty when another process leads a session under ``pid`` (``stamp`` differs, or was never read): what it holds is
    not the agent's. Zombies are not listed, they have ended.
    """
    if IS_WIN:
        return []
    try:
        candidates = psutil.pids()
    except (OSError, SystemError):
        logger.warning("managed_process_session_unlisted pid=%d", pid, exc_info=True)
        return []
    members: list[psutil.Process] = []
    for candidate in candidates:
        try:
            if os.getsid(candidate) != pid:
                continue
            member = psutil.Process(candidate)
            if member.status() == psutil.STATUS_ZOMBIE:
                continue
            if candidate == pid and not same_start(member, stamp):
                return []
            members.append(member)
        except (psutil.Error, OSError, SystemError):
            # A process that ended between the listing and the read, or one the host may not read: not one to end.
            continue
    return members
