"""Real-model check that an output cut inside a private key keeps its tail and shows no line of the key.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model (POS: the whole server path, a real provider call, the real bash tool and local executor, SSE back)
- A Python program and a shell command that print the same 369 145 characters with one private key across the head of the cut (POS: the output the
  executor caps at 200 000 characters)

[OUTPUT]
- Fails when a line of the key's body is in the spilled output, in an event of the stream or in a message handed to the model, when the end marker
  is not followed by the notice of the cut, or when the end of the output is gone.

[POS]
The executor keeps the first 30% and the last 70% of an output over the cap, then masks keys, and a lone Python program and a shell command are cut in
two places: ``ExecutionResult`` for the program, the persistent shell's stream buffer for the command. A key whose end marker the cut dropped is
masked to the end of its text, which takes the notice and the tail with it; the head closes that key where it ends. The key spans characters
59 110 to 60 963 of the output; the program's head ends at character 59 947 and the shell's at 60 000, both inside the body. The middle line is cut
away, which shows the output was cut, and the last line is the tail. The key header is put together from two pieces, so no request carries a whole one.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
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
_PYTHON_COMMAND = r"""python3 - <<'PY'
import base64, hashlib
begin = "-----BEGIN " + "PRIVATE KEY-----"
end = "-----END " + "PRIVATE KEY-----"
body = [base64.b64encode(hashlib.sha256(str(i).encode()).digest()).decode() for i in range(40)]
lines = [f"A line {i:06d} of ordinary program output text" for i in range(1285)]
lines += [begin, *body, end]
lines += [f"B line {i:06d} of ordinary program output text" for i in range(6700)]
lines[3000] = "SENTINEL_MID"
lines.append("SENTINEL_LAST")
print("\n".join(lines))
PY"""
_SHELL_COMMAND = r"""awk 'BEGIN {
for (i = 0; i < 1285; i++) printf "A line %06d of ordinary program output text\n", i
print "-----BEGIN " "PRIVATE KEY-----"
for (i = 0; i < 40; i++) printf "KEYBODY%037d\n", i
print "-----END " "PRIVATE KEY-----"
for (i = 0; i < 6700; i++) printf "%s line %06d of ordinary program output text\n", (i == 1674 ? "SENTINEL_MID" : "B"), i
print "SENTINEL_LAST"
}'"""
_PROMPT = (
    "Use bash_code_execute_tool exactly once to run this command. Copy it exactly, every line:\n"
    "{command}\n"
    "Then answer with the single word DONE."
)
# Where each executor leaves the notice of its cut: the program is cut by ``smart_truncate``, the shell by the stream buffer.
_CASES = [
    pytest.param(_PYTHON_COMMAND, r"\[Truncated: \d+ chars -> first \d+ \+ last \d+\]", id="python_program"),
    pytest.param(_SHELL_COMMAND, r"\[System Warning: The middle \d+ characters of output were truncated", id="shell_command"),
]


def _key_body_lines(command: str) -> list[str]:
    """The body lines of the key, from a run of the command here: what the model's run prints is the same text."""
    printed = subprocess.run(command, shell=True, capture_output=True, text=True, check=True, timeout=30)  # noqa: S602
    assert len(printed.stdout) > 300_000, "the output must be far over the 200 000 character cap"
    lines = printed.stdout.splitlines()
    return lines[lines.index(_BEGIN) + 1 : lines.index(_END)]


def _spilled_outputs(workspace: Path) -> list[Path]:
    """Where a long foreground output is kept whole: ``.context/<chat>/evicted/`` under the workspace."""
    return sorted(workspace.glob(".context/*/evicted/output_*"))


@pytest.mark.parametrize(("command", "notice"), _CASES)
def test_an_output_cut_inside_a_private_key_keeps_its_tail_and_shows_no_line_of_the_key(
    client: TestClient, sent: list[list[dict[str, object]]], command: str, notice: str
) -> None:
    body = _key_body_lines(command)
    chat_id = new_chat(client)

    answer, events, tool_calls = perform_agent_stream(
        client, _PROMPT.format(command=command), chat_id, model_selection=get_lite_model_selection()
    )
    check_e2e_errors(events)

    handed_back = tool_message_texts(sent)
    assert handed_back, "the model never called the bash tool"
    spilled = _spilled_outputs(asyncio.run(harness_workspace(chat_id)))
    assert len(spilled) == 1, f"expected one spilled output, found {spilled}"
    text = spilled[0].read_text(encoding="utf-8")
    assert spilled[0].name in "\n".join(handed_back), "the model was not pointed at the spilled output"

    assert "SENTINEL_MID" not in text, "the output was not cut, so the cut proves nothing"
    assert "SENTINEL_LAST" in text, "the end of the output went with the key"
    assert re.search(re.escape(_END) + r"\n\n" + notice, text), "the key was not closed where the cut fell"
    seen_by_the_user = text + json.dumps(events, ensure_ascii=False) + "\n".join(handed_back)
    assert [line for line in body if line in seen_by_the_user] == [], "a line of the key's body got out"
    print(
        f"E2E_KEY_CUT: chat={chat_id} tool_calls={tool_calls} spill={spilled[0].name} spill_chars={len(text)} "
        f"redacted_blocks={text.count('...redacted...')} answer_end={answer.strip()[-40:]!r}"
    )
