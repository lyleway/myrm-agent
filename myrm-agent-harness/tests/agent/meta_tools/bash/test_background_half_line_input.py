"""A model that answers a background job the way a person at a terminal does: types part of a line, then ends the input.

The real bash tool starts the job on a pseudo-terminal and the real process tool carries the model's ``write_stdin``,
``submit_stdin`` and ``close_stdin`` calls to it. The job keeps the terminal modes a fresh job has: the test sets none
up, so what ends the input is what the terminal does by default, and what the terminal echoes of the typed text is
what the model reads ahead of the job's own output.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import shlex
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.detection import redact_leaks
from myrm_agent_harness.core.context_vars import workspace_root_var
from tests.agent.meta_tools.bash.real_stack import RealBashStack

pytestmark = pytest.mark.usefixtures("jobs")

_ENDS_WITHIN_SECONDS = 10
# BSD ``wc`` pads its number where GNU ``wc`` does not, so the job labels the count to stay readable on both. The ``|``
# delimiter keeps ``count=/`` out of the path layer, which reads ``key=/...`` as an absolute path.
_COUNT_THE_INPUT = "wc -c | sed 's/^ *//; s|^|count=|'"
# What the model sends before it closes the input, and the bytes the job then reports.
_TYPED_THEN_CLOSED = {
    "text-without-a-newline": ([("write_stdin", "hello")], 5),
    "text-in-two-writes": ([("write_stdin", "ab"), ("write_stdin", "cd")], 4),
    "a-whole-line": ([("submit_stdin", "hello")], 6),
    "a-whole-line-and-text-after-it": ([("submit_stdin", "hello"), ("write_stdin", "ab")], 8),
    "nothing": ([], 0),
}
_HALF = "HALF_9f3c2a71b0"
_DIGEST = "DIGEST_" + hashlib.sha256(_HALF.encode()).hexdigest()[:12]
_ECHO_SHOWS_WITHIN_SECONDS = 5
_POLL_EVERY_SECONDS = 0.05
# The digest job is a script file in the workspace: ``python3 -c`` is refused in the background, a script file is not.
_DIGEST_SCRIPT = (
    "import hashlib, sys\n"
    "data = sys.argv[1].encode() if len(sys.argv) > 1 else sys.stdin.buffer.read()\n"
    "print('DIGEST_' + hashlib.sha256(data).hexdigest()[:12])\n"
)
# A job that prints the digest of what it was sent, and what lets it: the model creating the flag file once it has read
# the echo of its typing, or the model closing the input.
_REPORTS = {
    "when-let-go": ("until [ -e {flag} ]; do sleep 0.05; done; python3 digest.py " + _HALF, False),
    "when-the-input-ends": ("python3 digest.py", True),
}


async def _start(real_stack: RealBashStack, command: str) -> int:
    (real_stack.workspace / "digest.py").write_text(_DIGEST_SCRIPT, encoding="utf-8")
    token = workspace_root_var.set(str(real_stack.workspace))
    try:
        return await real_stack.start_background(command)
    finally:
        workspace_root_var.reset(token)


async def _act(real_stack: RealBashStack, pid: int, action: str, **arguments: object) -> dict[str, object]:
    reply = await real_stack.process_tool.ainvoke({"action": action, "pid": pid, **arguments}, config=real_stack.config)
    assert isinstance(reply, dict)
    content = reply["content"]
    assert isinstance(content, dict)
    return content


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(_TYPED_THEN_CLOSED))
async def test_closing_the_input_ends_a_job_that_counts_its_input_however_the_last_line_ended(
    real_stack: RealBashStack, case: str
) -> None:
    typed, counted = _TYPED_THEN_CLOSED[case]
    pid = await _start(real_stack, _COUNT_THE_INPUT)
    try:
        for action, data in typed:
            assert (await _act(real_stack, pid, action, data=data))["ok"] is True
        assert (await _act(real_stack, pid, "close_stdin"))["closed"] is True
        await _act(real_stack, pid, "wait", timeout_seconds=_ENDS_WITHIN_SECONDS)
        content = await real_stack.read_job(pid)
    finally:
        await real_stack.stop_job(pid)

    assert content["exit_code"] == 0, f"{case}: the job still ran {_ENDS_WITHIN_SECONDS} s after its input was closed"
    stdout = content["stdout"]
    assert isinstance(stdout, list)
    output = "\n".join(str(line) for line in stdout)
    assert re.search(rf"count={counted}\s*$", output), f"{case}: expected a count of {counted}, got {output!r}"


@pytest.mark.asyncio
async def test_closing_the_input_leaves_a_job_that_does_not_read_it_running(real_stack: RealBashStack) -> None:
    pid = await _start(real_stack, "echo up; sleep 60")
    try:
        assert (await _act(real_stack, pid, "write_stdin", data="hello"))["ok"] is True
        assert (await _act(real_stack, pid, "close_stdin"))["closed"] is True
        await _act(real_stack, pid, "wait", timeout_seconds=2)
        content = await real_stack.read_job(pid)
    finally:
        await real_stack.stop_job(pid)

    assert content["exit_code"] is None
    assert content["status"] == "running"


async def _read_the_echo_of(real_stack: RealBashStack, pid: int, typed: str) -> None:
    """Read the job's output the way the model does, until the text it typed shows as the line the job has not finished."""
    for _ in range(round(_ECHO_SHOWS_WITHIN_SECONDS / _POLL_EVERY_SECONDS)):
        if str((await real_stack.read_job(pid)).get("partial_line", "")).startswith(typed):
            return
        await asyncio.sleep(_POLL_EVERY_SECONDS)
    pytest.fail(f"the echo of {typed!r} did not show as the unfinished line within {_ECHO_SHOWS_WITHIN_SECONDS} s")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(_REPORTS))
async def test_a_job_reports_on_a_line_of_its_own_after_the_model_typed_part_of_a_line(
    real_stack: RealBashStack, tmp_path: Path, case: str
) -> None:
    command, closes_the_input = _REPORTS[case]
    flag = tmp_path / "go"
    pid = await _start(real_stack, command.format(flag=shlex.quote(str(flag))))
    try:
        assert (await _act(real_stack, pid, "write_stdin", data=_HALF))["ok"] is True
        await _read_the_echo_of(real_stack, pid, _HALF)
        if closes_the_input:
            assert (await _act(real_stack, pid, "close_stdin"))["closed"] is True
        else:
            flag.touch()
        await _act(real_stack, pid, "wait", timeout_seconds=_ENDS_WITHIN_SECONDS)
        content = await real_stack.read_job(pid)
    finally:
        await real_stack.stop_job(pid)

    stdout = content["stdout"]
    assert isinstance(stdout, list)
    lines = [str(line) for line in stdout]
    assert len(lines) == 2 and lines[0].startswith(_HALF) and lines[1] == _DIGEST, f"{case}: {lines!r}"
    # Joined to the echo of the typed text, the digest is one long token, which credential redaction hides.
    assert _DIGEST in redact_leaks("\n".join(lines)), f"{case}: the digest was hidden"
