"""Integration: the host's interceptor hears what the agent typed, through the real bash tool.

The tool hands the executor a script that starts with an init header; the command the model wrote is only in
``original_code``. The interceptor must be told the command as typed (a header would make every command look the
same), and a Python run and a background job must be reported too. Everything runs for real: the tool, BashExecutor,
LocalExecutor and a shell or Python subprocess.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.code_execution.executors.base import get_executor
from myrm_agent_harness.toolkits.code_execution.executors.local.executor import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.interceptor import ActionPayload, set_execution_interceptor
from tests.agent.meta_tools.bash.real_stack import SESSION_ID, RealBashStack

_INIT_HEADER = "Resilience Init Script"


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, ActionPayload]] = []

    async def before_action(self, workspace_path: str, action_type: str, payload: ActionPayload) -> None:
        self.calls.append((workspace_path, action_type, payload))

    @property
    def reports(self) -> list[tuple[str, ActionPayload]]:
        return [(action_type, payload) for _, action_type, payload in self.calls]


@pytest.fixture
def recorder() -> Iterator[_Recorder]:
    recorded = _Recorder()
    set_execution_interceptor(recorded)
    yield recorded
    set_execution_interceptor(None)


@pytest.mark.parametrize("command", ["ls", "echo hi", "cat f.txt", "python build.py"])
async def test_a_foreground_command_is_reported_as_typed_behind_the_init_header(
    real_stack: RealBashStack, recorder: _Recorder, command: str
) -> None:
    (real_stack.workspace / "f.txt").write_text("x\n", encoding="utf-8")
    executor = get_executor()
    assert isinstance(executor, LocalExecutor)

    with patch.object(executor, "execute_bash", wraps=executor.execute_bash) as execute_bash:
        await real_stack.run(command)

    handed_over = execute_bash.call_args.args[0]
    assert _INIT_HEADER in handed_over.code, "the shell no longer gets the init header; this test lost its premise"
    assert handed_over.original_code == command
    assert recorder.reports == [("bash", {"command": command, "session_id": SESSION_ID, "external_effects": []})]


async def test_a_python_run_is_reported_through_the_tool(real_stack: RealBashStack, recorder: _Recorder) -> None:
    output = await real_stack.run("x = 1 + 1\nprint(x)")

    assert "2" in output, "the Python source did not run"
    assert recorder.reports == [("python", {"session_id": SESSION_ID})]


async def test_a_background_job_is_reported_as_typed_and_stopping_it_is_not(
    real_stack: RealBashStack, recorder: _Recorder
) -> None:
    pid = await real_stack.start_background("sleep 30")
    await real_stack.stop_job(pid)

    assert recorder.reports == [("bash", {"command": "sleep 30", "session_id": SESSION_ID, "external_effects": []})]
