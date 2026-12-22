"""Shared data types for the background bash-process registry.

These dataclasses / exception / typing aliases live in a dedicated module
so that:

1. The registry implementation file stays small enough to fit one screen
   of mental working set (logic + I/O without a 400-line type block).
2. Downstream consumers (bash tool, surface tools) can import the
   snapshot type without pulling in the registry singleton and its
   ``atexit`` hook — useful for type-only imports in callsites that
   never spawn jobs.

[INPUT]
- none (imports no other project module)

[OUTPUT]
- BackgroundProcessInfo: Snapshot dataclass exposed to UI/LLM.
- BackgroundQuotaError: Per-session concurrency cap breach.
- OutputTail: What a job's output read returns: the newest lines of each stream, whether older ones fell off a ring or out of the window, how many lines the view leaves out, and the path of the log that holds them.
- FinishListener / ProgressListener: Async callback type aliases used by
  the bash tool to bridge registry lifecycle events into ``ptc_notify`` UI
  updates.
- OUTPUT_RING_LINES / WAIT_MAX_SECONDS / INPUT_WAIT_IDLE_SECONDS: the limits ``bash_process_tool`` reports
  to the model (how many lines of a stream a job keeps, the longest one ``wait`` blocks, how long a silent
  job with open stdin waits before it is flagged).
- compute_waiting_for_input / build_input_wait_hint: whether a silent job with open stdin is flagged, and the
  note sent with the flag (the job may be waiting for input or just quiet; how to answer it or ignore it).

[POS]
PTC-adjacent runtime helper. Pure data types and the limits shared by the registry and the tool's schema and
descriptions — no I/O, no logging.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import NotRequired, TypedDict

# Lines of each stream a job keeps for ``output`` (the newest ones); older lines fall off the ring.
OUTPUT_RING_LINES = 200

# The longest one ``wait`` blocks. It stays under the 120 s deadline the tool executor gives ``bash*`` tools
# (``get_tool_timeout``): a call that reaches the deadline is cut off and retried, so a limit at or above it
# would never return its own ``still_running`` result.
WAIT_MAX_SECONDS = 100

# Idle time after last stdout/stderr before a running job is flagged as likely waiting for stdin.
INPUT_WAIT_IDLE_SECONDS = 15.0


def compute_waiting_for_input(
    *,
    status: str,
    last_output_at: float,
    started_at: float,
    stdin_closed: bool,
    stdin_available: bool,
    now: float | None = None,
) -> bool:
    """True when a running job has an open stdin and has been idle long enough."""
    if status != "running" or stdin_closed or not stdin_available:
        return False
    ts = now if now is not None else time.time()
    anchor = last_output_at if last_output_at > 0 else started_at
    return (ts - anchor) >= INPUT_WAIT_IDLE_SECONDS


def build_input_wait_hint(info: BackgroundProcessInfo) -> str:
    """The note sent with ``waiting_for_input``: a silent job with open stdin is waiting for input or just quiet.

    The wording is fixed: what the job printed reaches the model only through the ``partial_line`` field.
    """
    if not info.waiting_for_input:
        return ""
    anchor = info.last_output_at if info.last_output_at > 0 else info.started_at
    idle_sec = max(0, int(time.time() - anchor))
    return (
        f"No new output for {idle_sec} s and stdin is open. If partial_line (or the latest output) asks something, "
        "answer with submit_stdin (text + Enter; write_stdin sends raw text, close_stdin sends EOF) "
        "or the Activity panel Send input; otherwise the job may just be quiet: "
        "ignore this hint unless the command is expected to read input."
    )


class BackgroundQuotaError(RuntimeError):
    """Raised when a session would exceed its allowed concurrent background jobs."""

    def __init__(self, session_id: str | None, limit: int) -> None:
        super().__init__(f"Session {session_id!r} already has {limit} active background jobs.")
        self.session_id = session_id
        self.limit = limit


class OutputTail(TypedDict):
    """The newest lines of a job's two streams, as ``get_output`` reads them from the ring tails."""

    stdout: list[str]
    stderr: list[str]
    # True once the oldest lines are missing from this view: a stream's ring turned over or its window was cut.
    dropped: bool
    # Lines the job printed that this view does not show: fallen off a ring, left out of the window, or older than the
    # lines asked for. Present only when above zero.
    omitted_lines: NotRequired[int]
    # Workspace-relative path of the log that holds them; present only when ``omitted_lines`` is and the job has a log.
    log_file: NotRequired[str]


@dataclass
class BackgroundProcessInfo:
    """Snapshot of a tracked background process (LLM/UI consumable).

    ``last_progress`` is the most recent ptc_notify payload distilled out of
    stdout/stderr (explicit ``MYRM_PROGRESS`` marker or heuristic ``42%`` /
    ``3/10 tests`` parse). It lets ``bash_process_tool`` list action answer the
    "how far along is each background job?" question in a single token-cheap
    call instead of forcing the LLM to follow up with one
    ``bash_process_tool(action='output')`` per pid. The ``updated_at`` epoch second is
    embedded by the registry so a multi-minute-old snapshot is recognisable
    without extra bookkeeping.

    ``leftover_processes`` counts the processes found still running in the job's
    process group: after a finished job (detached daemons) or after a kill that
    did not reach them. Zero means none was found; a process that started its
    own session is not looked for.

    ``finished_at`` is the epoch second the job's reader settled it, exited or killed. It is ``None``
    while the job runs, and between a kill marking the job killed and the reader settling it.
    ``uptime_seconds`` counts up to it, so a finished job is read with the same time however late.
    """

    job_id: str
    pid: int
    command: str
    session_id: str | None
    started_at: float
    status: str  # "running" | "exited" | "killed"
    vault_log_ref: str | None = None
    exit_code: int | None = None
    error_category: str | None = None
    last_stdout_tail: list[str] = field(default_factory=list)
    last_stderr_tail: list[str] = field(default_factory=list)
    last_progress: dict[str, object] | None = None
    last_output_at: float = 0.0
    waiting_for_input: bool = False
    stdin_closed: bool = False
    leftover_processes: int = 0
    finished_at: float | None = None

    @property
    def uptime_seconds(self) -> float:
        """How long the job ran: up to its end once recorded, otherwise up to now."""
        end = self.finished_at if self.finished_at is not None else time.time()
        return max(0.0, end - self.started_at)

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "job_id": self.job_id,
            "pid": self.pid,
            "command": self.command,
            "session_id": self.session_id,
            "started_at": self.started_at,
            "status": self.status,
            "exit_code": self.exit_code,
            "uptime_seconds": round(self.uptime_seconds, 2),
        }
        if self.error_category is not None:
            payload["error_category"] = self.error_category
        if self.last_progress is not None:
            payload["last_progress"] = self.last_progress
        if self.leftover_processes:
            payload["leftover_processes"] = self.leftover_processes
        if self.status == "running":
            payload["waiting_for_input"] = self.waiting_for_input
            payload["last_output_at"] = self.last_output_at
            payload["stdin_closed"] = self.stdin_closed
        return payload


FinishListener = Callable[[BackgroundProcessInfo], Awaitable[None]]
ProgressListener = Callable[[BackgroundProcessInfo, dict[str, object]], Awaitable[None]]


__all__ = [
    "INPUT_WAIT_IDLE_SECONDS",
    "OUTPUT_RING_LINES",
    "WAIT_MAX_SECONDS",
    "BackgroundProcessInfo",
    "BackgroundQuotaError",
    "FinishListener",
    "OutputTail",
    "ProgressListener",
    "build_input_wait_hint",
    "compute_waiting_for_input",
]
