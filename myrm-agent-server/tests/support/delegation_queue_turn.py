"""@input: pathlib, threading, tests.support.delegation_chores (DELEGATE_TOOL), tests.support.marked_command_lines (processes_with_marker), tests.support.tool_order_probe (STEP_LOG_NAME, read_steps, started_tags)
@output: SLOTS, Turn, Outcome
@pos: [T] the record of one delegation turn the API queue nodes share: ``Turn`` is a turn that has been sent and streams into ``events`` (what the stream announced, the step program's log, the processes left), ``Outcome`` is what it showed once five workers held the slots and once it had ended.
"""

from __future__ import annotations

import os
import signal
import threading
from dataclasses import dataclass, field
from pathlib import Path

from tests.support.delegation_chores import DELEGATE_TOOL
from tests.support.marked_command_lines import processes_with_marker
from tests.support.tool_order_probe import STEP_LOG_NAME, read_steps, started_tags

# The manager's concurrency slots: the delegations past them queue.
SLOTS = 5


@dataclass(frozen=True)
class Turn:
    """A turn of eight delegations that has been sent; ``events`` fills in while it streams."""

    chat_id: str
    workspace: Path
    script: Path
    events: list[dict[str, object]]
    failures: list[Exception]
    worker: threading.Thread

    def shell_steps_started(self) -> int:
        """How many different workers have started their shell step."""
        return len(set(started_tags(self.workspace / STEP_LOG_NAME)))

    def shell_steps_finished(self) -> int:
        return len(read_steps(self.workspace / STEP_LOG_NAME))

    def workers_announced(self) -> int:
        return sum(1 for event in list(self.events) if event.get("type") == "subagent_start")

    def delegations_announced(self) -> int:
        calls = {
            event.get("tool_call_id")
            for event in list(self.events)
            if event.get("type") == "tasks_steps" and event.get("tool_name") == DELEGATE_TOOL
        }
        return len(calls)

    def kill_leftovers(self) -> None:
        for pid in processes_with_marker(str(self.script)):
            os.kill(pid, signal.SIGKILL)


@dataclass(frozen=True)
class Outcome:
    """What a turn of delegations showed once five workers held the slots, and once it had ended."""

    chores: int
    delegations: int
    delegations_at_end: int
    announced_with_slots_full: int
    shell_steps_with_slots_full: int
    announced_at_end: int
    shell_steps_started: int
    shell_steps_finished: int
    ended: bool
    alive: list[int]
    stop_reason: str | None
    refusals: list[str]
    # The chore and the receipt of each stored delegation, in the order of the calls: shows which were turned away and which were blocked.
    calls: list[tuple[str, str]]
    # The roles of the stored messages after the turn's last answer: a settlement notice of a stopped worker would be one.
    appended_after_the_turn: list[str]
    # How the server's list of the chat's subagents (what the page's dashboard reads) counts them by status, once the turn has settled.
    subagent_statuses: dict[str, int]
    # The most workers whose runs overlapped, by the manager's own record of each run in that list.
    peak_running: int
    # The start of each listed worker's final reply: what a worker says of a shell step that did not end.
    worker_replies: list[str]
    event_types: dict[str, int]
    events: list[dict[str, object]] = field(repr=False)

    @property
    def conclusive(self) -> bool:
        """Whether all the chores were announced as delegations and five workers held the slots at once, so the rest were waiting.

        The manager's own record of the runs decides whether the slots were ever full: delegations that come in over several messages
        can each be announced after an earlier worker has ended, and then no worker waited for a slot.
        """
        return self.delegations == self.chores and self.announced_with_slots_full >= SLOTS and self.peak_running >= SLOTS
