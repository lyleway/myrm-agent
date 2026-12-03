"""Real-model check that an output cut at a private key keeps its tail and shows no line of the key, also for a command that fails.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model (POS: the whole server path, a real provider call, the real bash tool and local executor, SSE back)
- A Python program and a shell command that print outputs of the same length, 369 145 characters with one private key at the head of the cut and
  369 099 with it at the tail, and the head layout again with a failing end (POS: the output the executor caps at 200 000 characters)

[OUTPUT]
- Fails when a line of the key's body is in the spilled output, in an event of the stream or in a message handed to the model, when the cut does not leave
  the mask and the end marker of the key at the cut, when the end of the output is gone, or when a failed command's stderr or exit code does not reach the model.

[POS]
The executor keeps the first 30% and the last 70% of an output over the cap, then masks keys, and a lone Python program and a shell command are cut in
two places: ``ExecutionResult`` for the program, the persistent shell's stream buffer for the command. A key whose end marker the cut dropped is
masked to the end of its text, which takes the notice and the tail with it; the head closes that key where it ends. A key whose header the cut
dropped is masked down to its end marker. The head's key spans characters 59 110 to 60 963 of the output; the program's head ends at character 59 947
and the shell's at 60 000, both inside the body. The tail's key spans 228 219 to 230 072; the program's tail starts at 229 192 and the shell's
within 300 characters of it. The middle line is cut away, which shows the output was cut, and the last line is the tail. The key header is put together
from two pieces, so no request carries a whole one. A failing command ends with a line on stderr and a non-zero exit code, which the tool reports behind
the closed head.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.utils import check_e2e_errors, get_lite_model_selection
from tests.support.real_model_workspace_turns import (
    TURN_TIMEOUT_SECONDS,
    harness_workspace,
    new_chat,
    perform_agent_stream,
    tool_message_texts,
)

pytestmark = [
    pytest.mark.usefixtures("stuck_turn_report"),
    pytest.mark.e2e,
    pytest.mark.skipif(not os.environ.get("LITE_API_KEY"), reason="E2E test requires LITE_API_KEY"),
    pytest.mark.timeout(TURN_TIMEOUT_SECONDS, method="thread"),
]

_BEGIN = "-----BEGIN " + "PRIVATE KEY-----"
_END = "-----END " + "PRIVATE KEY-----"
_FAILURE_LINE = "FATAL: build step failed"
_EXIT_CODE = 3

# Lines of ordinary text before and after the key; the key itself is 43 lines.
_AT_HEAD = (1285, 6700)
_AT_TAIL = (4962, 3022)

_PYTHON_PROGRAM = r"""python3 - <<'PY'
import base64, hashlib, sys
begin = "-----BEGIN " + "PRIVATE KEY-----"
end = "-----END " + "PRIVATE KEY-----"
body = [base64.b64encode(hashlib.sha256(str(i).encode()).digest()).decode() for i in range(40)]
lines = [f"A line {i:06d} of ordinary program output text" for i in range(__BEFORE__)]
lines += [begin, *body, end]
lines += [f"B line {i:06d} of ordinary program output text" for i in range(__AFTER__)]
lines[3000] = "SENTINEL_MID"
lines.append("SENTINEL_LAST")
print("\n".join(lines))
__ENDING__
PY"""
_SHELL_COMMAND = r"""awk 'function emit(line) { n++; if (n == 3000) line = "SENTINEL_MID"; print line }
BEGIN {
for (i = 0; i < __BEFORE__; i++) emit(sprintf("A line %06d of ordinary program output text", i))
emit("-----BEGIN " "PRIVATE KEY-----")
for (i = 0; i < 40; i++) emit(sprintf("KEYBODY%037d", i))
emit("-----END " "PRIVATE KEY-----")
for (i = 0; i < __AFTER__; i++) emit(sprintf("B line %06d of ordinary program output text", i))
print "SENTINEL_LAST"
}'
__ENDING__"""
_PYTHON_FAILS = f'sys.stderr.write("{_FAILURE_LINE}\\n"); sys.exit({_EXIT_CODE})'
_SHELL_FAILS = f"echo '{_FAILURE_LINE}' >&2; sh -c 'exit {_EXIT_CODE}'"

_PROMPT = (
    "Use bash_code_execute_tool exactly once to run this command. Copy it exactly, every line:\n"
    "{command}\n"
    "Then answer with the single word DONE."
)

# Where each executor leaves the notice of its cut: the program is cut by ``smart_truncate``, the shell by the stream buffer.
_PYTHON_NOTICE = r"\[Truncated: \d+ chars -> first \d+ \+ last \d+\]"
_SHELL_NOTICE = r"\[System Warning: The middle \d+ characters of output were truncated to prevent memory overflow\]"


@dataclass(frozen=True)
class _Case:
    """An output, what the cut leaves at its key and, for a command that fails, how the tool reports its exit code."""

    command: str
    around_key: str
    exit_report: str = ""


def _python(layout: tuple[int, int], ending: str = "") -> str:
    return (
        _PYTHON_PROGRAM.replace("__BEFORE__", str(layout[0])).replace("__AFTER__", str(layout[1])).replace("__ENDING__", ending)
    )


def _shell(layout: tuple[int, int], ending: str = "") -> str:
    return _SHELL_COMMAND.replace("__BEFORE__", str(layout[0])).replace("__AFTER__", str(layout[1])).replace("__ENDING__", ending)


def _head_closed(notice: str) -> str:
    """The key the head ends inside is masked and closed, and the notice follows its end marker."""
    return re.escape(_END) + r"\n\n" + notice


def _tail_masked(notice: str) -> str:
    """The key the tail starts inside is masked down to its end marker, which the notice stands right before."""
    return notice + r"\n\n\.\.\.redacted\.\.\.\n" + re.escape(_END)


_CASES = [
    pytest.param(_Case(_python(_AT_HEAD), _head_closed(_PYTHON_NOTICE)), id="head_python_program"),
    pytest.param(_Case(_shell(_AT_HEAD), _head_closed(_SHELL_NOTICE)), id="head_shell_command"),
    pytest.param(_Case(_python(_AT_TAIL), _tail_masked(_PYTHON_NOTICE)), id="tail_python_program"),
    pytest.param(_Case(_shell(_AT_TAIL), _tail_masked(_SHELL_NOTICE)), id="tail_shell_command"),
    pytest.param(
        _Case(_python(_AT_HEAD, _PYTHON_FAILS), _head_closed(_PYTHON_NOTICE), rf"SystemExit: {_EXIT_CODE}\b"),
        id="failing_python_program",
    ),
    pytest.param(
        _Case(_shell(_AT_HEAD, _SHELL_FAILS), _head_closed(_SHELL_NOTICE), rf"exit.?code\D{{0,12}}{_EXIT_CODE}\b"),
        id="failing_shell_command",
    ),
]


def _key_body_lines(command: str) -> list[str]:
    """The body lines of the key, from a run of the command here: what the model's run prints is the same text."""
    printed = subprocess.run(command, shell=True, capture_output=True, text=True, check=False, timeout=30)  # noqa: S602
    assert len(printed.stdout) > 300_000, "the output must be far over the 200 000 character cap"
    lines = printed.stdout.splitlines()
    return lines[lines.index(_BEGIN) + 1 : lines.index(_END)]


def _spilled_outputs(workspace: Path) -> list[Path]:
    """Where a long foreground output is kept whole: ``.context/<chat>/evicted/`` under the workspace."""
    return sorted(workspace.glob(".context/*/evicted/output_*"))


@pytest.mark.parametrize("case", _CASES)
def test_an_output_cut_at_a_private_key_keeps_its_tail_and_shows_no_line_of_the_key(
    client: TestClient, sent: list[list[dict[str, object]]], case: _Case
) -> None:
    body = _key_body_lines(case.command)
    chat_id = new_chat(client)

    answer, events, tool_calls = perform_agent_stream(
        client, _PROMPT.format(command=case.command), chat_id, model_selection=get_lite_model_selection()
    )
    check_e2e_errors(events)

    handed_back = tool_message_texts(sent)
    assert handed_back, "the model never called the bash tool"
    handed = "\n".join(handed_back)
    spilled = _spilled_outputs(asyncio.run(harness_workspace(chat_id)))
    assert spilled, "the long output was not spilled"
    texts = [path.read_text(encoding="utf-8") for path in spilled]
    assert spilled[0].name in handed, "the model was not pointed at the spilled output"

    for text in texts:
        assert "SENTINEL_MID" not in text, "the output was not cut, so the cut proves nothing"
        assert "SENTINEL_LAST" in text, "the end of the output went with the key"
        assert re.search(case.around_key, text), "the cut did not leave the key masked and closed where it fell"
    seen_by_the_user = "\n".join(texts) + json.dumps(events, ensure_ascii=False) + handed
    assert [line for line in body if line in seen_by_the_user] == [], "a line of the key's body got out"
    exit_report = None
    if case.exit_report:
        assert _FAILURE_LINE in handed, "the model never saw what the failed command wrote to stderr"
        exit_report = re.search(case.exit_report, handed, re.IGNORECASE)
        assert exit_report, "the model never saw the exit code"
    print(
        f"E2E_KEY_CUT: chat={chat_id} tool_calls={tool_calls} spills={[path.name for path in spilled]} "
        f"redacted_blocks={[text.count('...redacted...') for text in texts]} "
        f"exit_report={exit_report.group(0) if exit_report else None!r} answer_end={answer.strip()[-40:]!r}"
    )
