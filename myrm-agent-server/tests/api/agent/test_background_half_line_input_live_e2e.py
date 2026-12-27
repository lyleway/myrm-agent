"""Real-model check that a model that types part of a line to a background job and then ends its input ends the job.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model (POS: the whole server path, a real provider call, real shell tools, SSE back)
- A background job that reads its input to the end and prints a digest of it (POS: a result only the output of the job can hold, and one that changes with every byte the job read)
- The host as it is, and a container host whose sandbox probe finds no OS sandbox (POS: ``tests/support/container_host.py``, which supplies the ``pty_spawns`` fixture)

[OUTPUT]
- Fails when the model did not send the text without a newline and then close the input, when no ``bash_process_tool`` result carries the digest of
  exactly that text, when the answer of the model does not, or, on the container host, when the job did not run on a pseudo-terminal.

[POS]
A terminal hands a reader the unfinished line on the first end-of-input byte and ends the input only on a second one, so closing the input of a job on a
pseudo-terminal that was sent text without a newline takes two. A container host spawns every background job on a pseudo-terminal; a developer Mac has its
sandbox on and takes the pipe path, where closing the input is end of file at once, so the host as it is holds the behaviour the container host must match.
"""

from __future__ import annotations

import hashlib
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.utils import check_e2e_errors, get_lite_model_selection
from tests.support.real_model_workspace_turns import (
    TURN_TIMEOUT_SECONDS,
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

# The bash tool refuses a background job that is a lone ``python -c`` and a ``$(...)`` substitution. The job prints
# nothing until its input ends, so the echo of the typed text is the first thing on its line; openssl then reads the
# input to its end and the pipeline prints the 12-character prefix of its sha256 as ``DIGEST_<prefix>``.
_DIGEST_JOB = "openssl dgst -sha256 -r | cut -c1-12 | sed 's/^/DIGEST_/'"
_PROMPT = (
    "Use bash_code_execute_tool exactly once, with run_in_background=true, to run this command. Copy it exactly:\n"
    "{command}\n"
    "Then call bash_process_tool for the pid of that job, in this order: "
    "action=write_stdin with data exactly {half} (no newline and no other character after it); "
    "action=close_stdin; action=wait (timeout_seconds=20); action=output. "
    "Finally answer with the DIGEST_ line the job printed and nothing else."
)


def test_a_job_whose_input_is_closed_after_a_half_line_ends_and_reports_what_it_read(
    client: TestClient, sent: list[list[dict[str, object]]], pty_spawns: list[bool] | None
) -> None:
    half = f"HALF_{uuid.uuid4().hex[:10]}"
    digest = "DIGEST_" + hashlib.sha256(half.encode()).hexdigest()[:12]
    chat_id = new_chat(client)

    answer, events, _ = perform_agent_stream(
        client,
        _PROMPT.format(command=_DIGEST_JOB, half=half),
        chat_id,
        model_selection=get_lite_model_selection(),
    )
    check_e2e_errors(events)

    if pty_spawns is not None:
        assert pty_spawns and all(pty_spawns), f"the job did not run on a pseudo-terminal: {pty_spawns}"
    calls = tool_call_arguments(sent, "bash_process_tool")
    sends = [(call.get("action"), call.get("data")) for call in calls if call.get("action") in ("write_stdin", "submit_stdin")]
    assert sends == [("write_stdin", half)], calls
    assert any(call.get("action") == "close_stdin" for call in calls), calls
    handed_back = tool_message_texts(sent)
    assert any(digest in text for text in handed_back), handed_back
    assert digest in answer, answer
