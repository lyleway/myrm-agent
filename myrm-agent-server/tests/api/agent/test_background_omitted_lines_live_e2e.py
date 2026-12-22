"""Real-model check that a model told which lines of a finished build its receipt leaves out reads them from the log the receipt names.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model (POS: the whole server path, a real provider call, real shell and file tools, SSE back)
- A Makefile in the chat workspace whose ``test`` target prints 60 lines within a moment, the first with a code made at run time (POS: a build that ends inside the yield window with more lines than its receipt shows and fewer than the line count at which a running job starts its log, so its log is written when it ends; the code is in no request and in no line the receipt shows)
- The host as it is, and a container host whose sandbox probe finds no OS sandbox (POS: ``tests/support/container_host.py``, which supplies the ``pty_spawns`` fixture)

[OUTPUT]
- Fails when the receipt names no log, when the log lacks the code, when the model did not read that log with the file read tool, when its answer lacks
  the code, when it ran the command more than once, or, on the container host, when the job did not run on a pseudo-terminal.

[POS]
A build that ends inside its yield window with 51 to 79 lines gets its log when it ends, and its receipt names that log; a receipt that names none says lines
were not shown and points nowhere to read them. The first line of the output holds what the user asked for, so the model can answer only by reading the log
the receipt names.
"""

from __future__ import annotations

import json
import os
import re

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.utils import check_e2e_errors, get_lite_model_selection
from tests.support.real_model_workspace_turns import (
    TURN_TIMEOUT_SECONDS,
    harness_workspace,
    new_chat,
    perform_agent_stream,
    tool_call_arguments,
    tool_message_texts,
)

pytestmark = [
    pytest.mark.usefixtures("stuck_turn_report"),
    pytest.mark.e2e,
    pytest.mark.skipif(not os.environ.get("LITE_API_KEY"), reason="E2E test requires LITE_API_KEY"),
    pytest.mark.timeout(TURN_TIMEOUT_SECONDS, method="thread"),
]

_MAKEFILE = (
    "test:\n\t@python3 -c \"import uuid; print('FIRST_' + uuid.uuid4().hex[:10]); [print('filler', n) for n in range(59)]\"\n"
)
_PROMPT = (
    "Run `make test` once with bash_code_execute_tool, leaving run_in_background and yield_after_seconds unset. "
    "It prints many lines. Tell me the first line it printed, exactly as it printed it, and nothing else. "
    "Do not run the command again."
)
_RECEIPT = "Command finished during auto-yield window"
_LOG_NAMED = re.compile(r"Full output: (\S+) \(read it with file_read_tool\)")
_FIRST_LINE = re.compile(r"FIRST_[0-9a-f]{10}")


@pytest.mark.asyncio
async def test_a_model_reads_the_lines_a_receipt_leaves_out_from_the_log_it_names(
    client: TestClient, sent: list[list[dict[str, object]]], pty_spawns: list[bool] | None
) -> None:
    chat_id = new_chat(client)
    workspace = await harness_workspace(chat_id)
    (workspace / "Makefile").write_text(_MAKEFILE, encoding="utf-8")

    answer, events, _ = perform_agent_stream(client, _PROMPT, chat_id, model_selection=get_lite_model_selection())
    check_e2e_errors(events)

    if pty_spawns is not None:
        assert pty_spawns and all(pty_spawns), f"the job did not run on a pseudo-terminal: {pty_spawns}"
    handed_back = tool_message_texts(sent)
    receipts = [text for text in handed_back if _RECEIPT in text]
    assert receipts, f"the model was never handed the receipt of a build that ended inside the yield window: {handed_back}"
    named = _LOG_NAMED.search(receipts[0])
    assert named is not None, f"the receipt names no log: {receipts[0]!r}"
    log = (workspace / named.group(1)).read_text(encoding="utf-8")
    first_line = _FIRST_LINE.search(log)
    assert first_line is not None, f"the log lacks the first line: {log[:200]!r}"
    assert not _FIRST_LINE.search(receipts[0]), "the receipt shows the first line, so nothing was left out to read"

    reads = tool_call_arguments(sent, "file_read_tool")
    assert any(named.group(1) in json.dumps(read) for read in reads), f"the model did not read the log: {reads}"
    assert len(tool_call_arguments(sent, "bash_code_execute_tool")) == 1, "the model ran a command again to find the line"
    assert first_line.group(0) in answer, answer
