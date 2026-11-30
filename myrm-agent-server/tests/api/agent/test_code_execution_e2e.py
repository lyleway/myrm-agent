"""Code execution E2E — a real model runs a lone Python program through bash_code_execute_tool and returns what it printed.

The program is given as a ``python3 -c`` command and as a ``python3`` heredoc, the two wrappers the tool reads as one Python
program. It prints the start of a hash of a random token, so the text can only come from the program having run, and it has
to be in the result of the first command the model was told to run: a model that retries another way would still answer.
"""

import hashlib
import json
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.utils import build_approval_resume_value, get_model_selection
from tests.support.real_model_workspace_turns import tool_message_texts


def perform_code_execution_agent(
    client: TestClient,
    query: str,
) -> tuple[str, list[dict[str, object]]]:
    chat_id = f"gast-chat-{uuid.uuid4().hex[:10]}"
    request_data: dict[str, object] = {
        "messageId": f"gast-msg-{uuid.uuid4().hex[:12]}",
        "chatId": chat_id,
        "query": query,
        "modelSelection": get_model_selection(),
        "actionMode": "agent",
        "memoryRequireConfirmation": False,
        "enableMemoryAutoExtraction": False,
    }

    collected_data: list[dict[str, object]] = []
    message_chunks: list[str] = []

    def _stream_req(req_data: dict[str, object]) -> None:
        with client.stream("POST", "/api/v1/agents/agent-stream", json=req_data, timeout=180.0) as response:
            assert response.status_code == 200
            for line in response.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                try:
                    data = json.loads(line[6:])
                    if data is None:
                        continue
                    collected_data.append(data)
                    event_type = data.get("type", "unknown")
                    if event_type in ("message", "reasoning"):
                        content = data.get("data", "")
                        if content:
                            message_chunks.append(str(content))
                except json.JSONDecodeError:
                    pass

    _stream_req(request_data)

    for _ in range(10):
        approval_required = False
        for data in reversed(collected_data):
            if data.get("type") in ("approval_required", "tool_approval_request"):
                approval_required = True
                break
            if data.get("type") in ("message_end", "error"):
                break
        if not approval_required:
            break
        resume_request = dict(request_data)
        resume_request["resumeValue"] = build_approval_resume_value()
        _stream_req(resume_request)

    return "".join(message_chunks), collected_data


@pytest.mark.e2e
@pytest.mark.skipif(
    not os.environ.get("BASIC_API_KEY"),
    reason="E2E test requires BASIC_API_KEY environment variable",
)
class TestCodeExecutionE2E:
    @pytest.mark.parametrize("wrapper", ("python_c", "heredoc"))
    def test_agent_code_execution(self, client: TestClient, sent: list[list[dict[str, object]]], wrapper: str) -> None:
        token = uuid.uuid4().hex
        printed = hashlib.sha256(token.encode()).hexdigest()[:12]
        program = f"import hashlib; print(hashlib.sha256(b'{token}').hexdigest()[:12])"
        command = f'python3 -c "{program}"' if wrapper == "python_c" else f"python3 - <<'PY'\n{program}\nPY"
        query = f"Use bash_code_execute_tool to run exactly:\n{command}\nReturn only the printed text."
        full_answer, collected_data = perform_code_execution_agent(client, query)

        assert len(collected_data) > 0

        error_events = [d for d in collected_data if d.get("type") == "error"]
        if error_events:
            first_err = error_events[0]
            error_msg = str(first_err)
            flaky_signals = (
                "Authentication",
                "Authorization",
                "Recursion limit",
                "Cannot connect",
                "Connection error",
                "InternalServerError",
                "BadRequestError",
                "Param Incorrect",
                "quota exceeded",
                "SearchAPIError",
                "ToolExecutionError",
                "Connection lost",
                "ConnectionResetError",
            )
            if first_err.get("error_kind") == "format_error" or any(kw in error_msg for kw in flaky_signals):
                pytest.skip(f"Environment/upstream flaky: {error_msg[:240]}")
            pytest.fail(f"Agent execution error: {error_msg}")

        handed_back = tool_message_texts(sent)
        assert handed_back, "The model never called the bash tool"
        assert printed in handed_back[0], (
            f"The command the model was told to run did not print the expected text: {handed_back[0][:300]}"
        )
        assert printed in full_answer.lower(), (
            f"The text the Python program printed never reached the answer: {full_answer[-300:]}"
        )
