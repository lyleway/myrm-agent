"""A model that answers a background job the way a person at a terminal does: types part of a line, then ends the input.

The real bash tool starts the job on a pseudo-terminal and the real process tool carries the model's ``write_stdin``,
``submit_stdin`` and ``close_stdin`` calls to it. The job keeps the terminal modes a fresh job has: the test sets none
up, so what ends the input is what the terminal does by default.
"""

from __future__ import annotations

import re

import pytest

from myrm_agent_harness.core.context_vars import workspace_root_var
from tests.agent.meta_tools.bash.real_stack import RealBashStack

pytestmark = pytest.mark.usefixtures("jobs")

_ENDS_WITHIN_SECONDS = 10
# The terminal echoes what the model typed onto the line the job's first output starts on, and BSD ``wc`` pads its
# number where GNU ``wc`` does not, so the job labels the count to stay readable on both.
_COUNT_THE_INPUT = "wc -c | sed 's/^ *//; s/^/count=/'"
# What the model sends before it closes the input, and the bytes the job then reports.
_TYPED_THEN_CLOSED = {
    "text-without-a-newline": ([("write_stdin", "hello")], 5),
    "text-in-two-writes": ([("write_stdin", "ab"), ("write_stdin", "cd")], 4),
    "a-whole-line": ([("submit_stdin", "hello")], 6),
    "a-whole-line-and-text-after-it": ([("submit_stdin", "hello"), ("write_stdin", "ab")], 8),
    "nothing": ([], 0),
}


async def _start(real_stack: RealBashStack, command: str) -> int:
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
