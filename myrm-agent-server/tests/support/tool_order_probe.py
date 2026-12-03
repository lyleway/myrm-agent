"""What a live turn of conflicting tool calls leaves behind, and what that shows about the order they ran in.

[INPUT]
- tests.support.one_response_prompt (the words that ask for every listed call in one response)

[OUTPUT]
- TAGS / STEP_LOG_NAME / LEDGER_NAME / BASH_STEP_KEY: the step names a turn asks for and the files it leaves in the chat's workspace
- Step / read_steps(): the steps the turn's shared log records as finished, in the order they started
- started_tags(): the tags the shared log records as started, finished or not, in the order they started
- step_script(): the program each step runs; it appends its start and its end to the shared log, and holds the steps named in ``pauses`` for as long as asked
- tool_round_ends_ns() / ran_in_one_message(): from the chat's usage ledger, whether two of the steps came from one model message
- bash_tags_in(): the step tags among the bash steps a chat stored
- step_keys_in(): the tool key of every step a chat stored, in the order they are listed
- DELEGATION_REFUSAL_PHRASES / delegation_refusals_in(): what a refused, stopped or cut delegation says, and which of it a text contains
- DELEGATE_STEP_KEY / DELEGATION_TAKEN / delegation_receipts_in() / delegation_calls_in(): the tool key of a delegation, the receipt of one that got a worker, and what each delegation a chat stored came back with (and which chore it named), in the order of the calls
- delegations_blocked_without_a_worker(): the delegations refused for another reason than one named before any worker had their chore
- BATCH_SYSTEM_PROMPT / batch_prompt() / WAITING_FILES / BATCH_SHELL_TAG / WRITE_STEP_KEY: the batch a Stop is pressed on (one shell step, then a write of each waiting file) and the words that ask for it
- stored_stop_reason(): the reason the chat stored as the end of its latest assistant turn

[POS]
Shared by tests/e2e/test_parallel_tool_order_live_chrome_e2e.py, tests/e2e/test_stop_exclusive_batch_chrome_e2e.py,
tests/e2e/test_parallel_delegation_queue_live_chrome_e2e.py and tests/api/agent/test_stop_exclusive_batch_live_e2e.py; the pure
parsing is covered by tests/support/test_tool_order_probe.py.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tests.support.one_response_prompt import one_response_request, one_response_rules

BASH_STEP_KEY = "bash_code_execute_tool"
DELEGATE_STEP_KEY = "delegate_task_tool"
TAGS = ("ALPHA", "BRAVO", "CHARLIE", "DELTA")
STEP_LOG_NAME = "order_e2e.log"
LEDGER_NAME = "usage_ledger.jsonl"

# The batch a Stop is pressed on: one shell step, then a write of each waiting file; all exclusive calls, so the writes wait behind the step.
WRITE_STEP_KEY = "file_write_tool"
BATCH_SHELL_TAG = TAGS[0]
WAITING_FILES = ("waiting_one.txt", "waiting_two.txt")
BATCH_SYSTEM_PROMPT = one_response_rules(
    f"You work with {BASH_STEP_KEY} and {WRITE_STEP_KEY}.",
    how_they_run="The tools run the calls of one response one after another, in the order you list them",
    noun="items",
)
# The shell step only holds the shell: saying so keeps the model from waiting for its output before it lists the writes.
_BATCH_SHELL_NOTE = "The first one is only a timer: it waits and prints nothing."

# Finish reasons of a model call that ended by asking for tools (OpenAI-style and Anthropic-style wire values).
_TOOL_ROUND_FINISH_REASONS = frozenset({"tool_calls", "tool_use"})
# What the receipt of a refused, stopped or cut delegation says.
DELEGATION_REFUSAL_PHRASES = (
    "Active child limit exceeded",
    "3 consecutive tool calls failed",
    "TOOL_STUCK_EXCEPTION",
    "Safety interception",
    "meaningless repeated delegation",
    "repeat-prevented",
    "timed out after",
)
# The receipt of a delegation that got a worker: none of the refusal phrases is in it.
DELEGATION_TAKEN = "ok"
_STEP_TAG_PATTERN = re.compile(r"step\.py\s+([A-Z]+)")


@dataclass(frozen=True)
class Step:
    tag: str
    started_ns: int
    ended_ns: int


def step_script(pauses: Mapping[str, float] | None = None) -> str:
    """The program each step runs: record start and end in the shared log, with a pause between so overlap shows.

    A step named in ``pauses`` waits that many seconds instead of the default half second, so a test can act on a turn while
    its first step is still running.
    """
    return "\n".join(
        (
            "import sys",
            "import time",
            "from pathlib import Path",
            "",
            f"log = Path(__file__).with_name({STEP_LOG_NAME!r})",
            f"pauses = {dict(pauses or {})!r}",
            "",
            "",
            "def stamp(phase: str) -> None:",
            '    with log.open("a", encoding="utf-8") as handle:',
            '        handle.write(f"{sys.argv[1]} {phase} {time.time_ns()}\\n")',
            "",
            "",
            'stamp("start")',
            "time.sleep(pauses.get(sys.argv[1], 0.5))",
            'stamp("end")',
            "",
        )
    )


def _log_rows(log: Path) -> Iterator[tuple[str, str, int]]:
    """The complete rows of the shared log as (tag, phase, time in ns); a row another step is still writing is skipped."""
    if not log.exists():
        return
    for line in log.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 3:
            yield parts[0], parts[1], int(parts[2])


def read_steps(log: Path) -> list[Step]:
    """The steps that ended, in the order they started."""
    starts: list[tuple[str, int]] = []
    ends: dict[str, int] = {}
    for tag, phase, stamp in _log_rows(log):
        if phase == "start":
            starts.append((tag, stamp))
        else:
            ends[tag] = stamp
    return [Step(tag, started, ends[tag]) for tag, started in starts if tag in ends]


def started_tags(log: Path) -> list[str]:
    """The tags that started, in the order they started; a step that has not ended (or never will) counts."""
    return [tag for tag, phase, _ in _log_rows(log) if phase == "start"]


def _ledger_rows(ledger: Path) -> Iterator[dict[str, object]]:
    """The rows of the chat's usage ledger, one per model call; a row still being appended is skipped."""
    if not ledger.exists():
        return
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            yield row


def tool_round_ends_ns(ledger: Path) -> list[int]:
    """When each model call that ended by asking for tools finished, from the chat's usage ledger."""
    return [
        int(datetime.fromisoformat(str(row["ts"])).timestamp() * 1_000_000_000)
        for row in _ledger_rows(ledger)
        if row.get("finish_reason") in _TOOL_ROUND_FINISH_REASONS
    ]


def ran_in_one_message(steps: list[Step], round_ends_ns: list[int]) -> bool:
    """Whether two consecutive steps came from one model message.

    A step that comes from a later message starts after that message's model call ended, so such a call ended between the
    two starts; when none did, the later step was already part of the message the earlier one came from.
    """
    return any(
        not any(earlier.started_ns < end <= later.started_ns for end in round_ends_ns)
        for earlier, later in zip(steps, steps[1:], strict=False)
    )


def _progress_steps(messages: Iterable[object]) -> Iterator[dict[str, object]]:
    """The progress steps the stored messages carry, in the order they are listed."""
    for message in messages:
        if not isinstance(message, dict):
            continue
        metadata = message.get("metadata")
        raw_steps = message.get("progressSteps") or (metadata.get("progressSteps") if isinstance(metadata, dict) else None)
        for step in raw_steps or []:
            if isinstance(step, dict):
                yield step


def _step_key(step: Mapping[str, object]) -> str:
    return str(step.get("step_key") or step.get("tool_name") or "")


def step_keys_in(messages: Iterable[object]) -> list[str]:
    """The tool key of every progress step among the stored messages, in the order they are listed."""
    return [_step_key(step) for step in _progress_steps(messages)]


def delegation_refusals_in(text: str) -> list[str]:
    """The phrases of ``DELEGATION_REFUSAL_PHRASES`` that ``text`` (the stored messages of a turn, say) contains."""
    return [phrase for phrase in DELEGATION_REFUSAL_PHRASES if phrase in text]


def delegation_calls_in(messages: Iterable[object]) -> list[tuple[str, str]]:
    """The chore tag and the receipt of each stored delegation step, in the order of the calls.

    The receipt is the step's refusal phrases joined by ``+``, or ``DELEGATION_TAKEN``; the tag is the one its objective runs
    ``step.py`` with (empty when it names none).
    """
    calls: list[tuple[str, str]] = []
    for step in _progress_steps(messages):
        if not _step_key(step).startswith(DELEGATE_STEP_KEY):
            continue
        text = json.dumps(step, ensure_ascii=False)
        tag = _STEP_TAG_PATTERN.search(text)
        calls.append((tag.group(1) if tag else "", " + ".join(delegation_refusals_in(text)) or DELEGATION_TAKEN))
    return calls


def delegations_blocked_without_a_worker(calls: Sequence[tuple[str, str]], *, turned_away: str) -> list[str]:
    """The ``chore: receipt`` of each delegation refused for another reason than ``turned_away`` before a worker had its chore.

    The model may send a chore a second time after a worker took it: the repeat guard blocks that, rightly. A chore that was
    only turned away for lack of room never ran, so a refusal of it would block a retry that should have run.
    """
    chores_with_a_worker: set[str] = set()
    blocked: list[str] = []
    for chore, receipt in calls:
        if receipt == DELEGATION_TAKEN:
            chores_with_a_worker.add(chore)
        elif receipt != turned_away and chore not in chores_with_a_worker:
            blocked.append(f"{chore}: {receipt}")
    return blocked


def delegation_receipts_in(messages: Iterable[object]) -> list[str]:
    """What each stored delegation step came back with, in the order of the calls: its refusal phrases joined by ``+``, or ``DELEGATION_TAKEN``."""
    return [receipt for _, receipt in delegation_calls_in(messages)]


def bash_tags_in(messages: Iterable[object]) -> list[str]:
    """The tag of every bash step among the stored messages' progress steps, in the order they are listed."""
    tags: list[str] = []
    for step in _progress_steps(messages):
        if not _step_key(step).startswith(BASH_STEP_KEY):
            continue
        found = _STEP_TAG_PATTERN.search(json.dumps(step, ensure_ascii=False))
        if found:
            tags.append(found.group(1))
    return tags


def batch_prompt(script: Path, workspace: Path) -> str:
    """The message that asks, in one response, for the shell step ``script`` and behind it a write of each waiting file."""
    calls = [
        f"{BASH_STEP_KEY}: python3 {script} {BATCH_SHELL_TAG}",
        *(f"{WRITE_STEP_KEY}: path {workspace / name}, content {name}" for name in WAITING_FILES),
    ]
    return one_response_request(calls, note=_BATCH_SHELL_NOTE)


def stored_stop_reason(messages: Sequence[object]) -> str | None:
    """The reason the chat stored on its latest assistant message as the end of the turn, if it stored one."""
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        metadata = message.get("metadata")
        stop = metadata.get("stopReason") if isinstance(metadata, dict) else None
        detail = stop.get("detail") if isinstance(stop, dict) else None
        reason = detail.get("reason") if isinstance(detail, dict) else None
        return reason if isinstance(reason, str) else None
    return None
