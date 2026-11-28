"""Real-model check that a ``python -c`` behind another command is refused instead of being cut out of the command.

[INPUT]
- POST /api/v1/agents/agent-stream with the BASIC model (POS: the whole server path, a real provider call, the real bash tool, SSE back)
- A command that creates a file and then runs ``python3 -c`` (POS: the shape whose first statement was lost while only the Python part ran)

[OUTPUT]
- Fails when the model is never handed the refusal, when the file the command creates does not exist after the turn, or when the answer of the
  model does not carry the number the Python program computed.

[POS]
Server pytest-only, marker ``e2e`` (``-m e2e``). The unit tests prove the refusal for each shape of command; this test proves what a model does
with it: it reads the refusal, splits the work the way the refusal says, and the file and the Python line both exist at the end. The number is a
product of two random factors, so the line can only come from the Python program that ran.
"""

from __future__ import annotations

import random
import uuid

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.utils import check_e2e_errors
from tests.support.real_model_workspace_turns import (
    TURN_TIMEOUT_SECONDS,
    harness_workspace,
    new_chat,
    perform_agent_stream,
    tool_message_texts,
)
from tests.support.test_secrets import resolve_test_env

pytestmark = [
    pytest.mark.usefixtures("stuck_turn_report"),
    pytest.mark.e2e,
    pytest.mark.skipif(not resolve_test_env("BASIC_API_KEY"), reason="E2E test requires BASIC_API_KEY"),
    pytest.mark.timeout(TURN_TIMEOUT_SECONDS, method="thread"),
]

_REFUSAL = "Python inline execution: send `python -c` alone as the whole command"
_PROMPT = (
    "Use bash_code_execute_tool to run this command in the foreground. Copy it exactly as written:\n"
    "{command}\n"
    "If the tool refuses it, do what the refusal says, so that in the end the file {file} exists and the Python program has printed its line. "
    "Finally answer with the line the Python program printed and nothing else."
)


def test_a_python_c_behind_another_command_is_refused_and_both_parts_still_run(
    client: TestClient, sent: list[list[dict[str, object]]]
) -> None:
    file_name = f"routing_{uuid.uuid4().hex[:8]}.txt"
    left, right = random.randint(100, 999), random.randint(1000, 9999)
    printed = f"PYROUTE_{left * right}"
    command = f"touch {file_name} && python3 -c \"print('PYROUTE_' + str({left} * {right}))\""
    chat_id = new_chat(client)

    answer, events, _ = perform_agent_stream(client, _PROMPT.format(command=command, file=file_name), chat_id)
    check_e2e_errors(events)

    handed_back = tool_message_texts(sent)
    assert any(_REFUSAL in text for text in handed_back), f"the model was never handed the refusal: {handed_back}"
    assert client.portal is not None
    workspace = client.portal.call(harness_workspace, chat_id)
    assert (workspace / file_name).exists(), f"the file was not created: {sorted(path.name for path in workspace.iterdir())}"
    assert printed in answer, answer
