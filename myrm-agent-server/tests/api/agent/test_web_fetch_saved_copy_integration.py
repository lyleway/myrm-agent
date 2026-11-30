"""The stored copy of a long page is filed in the saved message on the web_fetch step that read it, and nowhere else.

Real app, real agent, real web_fetch tool reading a page served on loopback, real persistence. Only the model is
scripted (a localhost OpenAI-compatible endpoint): it asks for the page, then answers once the tool has returned.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.api.agent.scripted_model import scripted_model_environment, stream_agent_turn, wait_for
from tests.support.scripted_openai_endpoint import ChatRequest, Reply, ScriptedOpenAIEndpoint

_WEB_FETCH = "web_fetch_tool"
_SHELL = "bash_code_execute_tool"
_ANSWER = "The page is long and titled Long Page 【1】."
# About 135 KB of text: far beyond the share of one page the model is given, so the rest is stored as a file.
_PARAGRAPHS = 1_500
_MODEL_SHARE_CHARS = 36_000
_DRAWER_PAGE_LINES = 1_000


def _long_page() -> bytes:
    body = "".join(
        f"<p>Paragraph {n}: the quick brown fox jumps over the lazy dog, again and again.</p>\n" for n in range(_PARAGRAPHS)
    )
    return f"<html><head><title>Long Page</title></head><body><h1>Long Page</h1>\n{body}</body></html>".encode()


class _PageHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        page = _long_page()
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, *_args: object) -> None:
        return


def _tool_text(request: ChatRequest) -> str | None:
    """What the newest tool message of the conversation says: the page the model was given."""
    for message in reversed(request.messages):
        if message.get("role") == "tool":
            content = message.get("content")
            return content if isinstance(content, str) else json.dumps(content)
    return None


def _model_calls(endpoint: ScriptedOpenAIEndpoint) -> list[ChatRequest]:
    """The agent's own calls to the model: only they offer its tools.

    The chat's helper calls (an analysis after the turn, say) offer none, and one can reach the endpoint after the
    agent's last call, so the newest request of the endpoint is not necessarily the agent's.
    """
    return [request for request in endpoint.requests if _WEB_FETCH in request.tool_names]


def _script_reading(page_url: str):  # noqa: ANN202 - a Script closure
    def script(request: ChatRequest) -> Reply:
        if _WEB_FETCH not in request.tool_names:
            return Reply(text="ok")
        if _tool_text(request) is None:
            return Reply(tool_name=_WEB_FETCH, tool_args={"urls": [page_url], "reason": "read the page the user named"})
        return Reply(text=_ANSWER)

    return script


@pytest.fixture
def page_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _PageHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/long"
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


@pytest.fixture
def scripted_model(
    page_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mock_load_user_configs: AsyncMock
) -> Iterator[ScriptedOpenAIEndpoint]:
    endpoint = ScriptedOpenAIEndpoint(_script_reading(page_url))
    with scripted_model_environment(endpoint, monkeypatch, tmp_path, mock_load_user_configs):
        yield endpoint
    endpoint.close()


@pytest.fixture
def evicted_files_api(app: FastAPI) -> None:
    # The shared test app mounts only the routers the other agent tests need; the stored copy is read through this one.
    app.include_router(import_module("app.api.files.evicted").router, prefix="/api/v1/files", tags=["files"])


def _read_whole_copy(client: TestClient, chat_id: str, ref: str) -> tuple[str, int]:
    """The stored copy as the drawer reads it, page by page, and the line count the server reports."""
    pages: list[str] = []
    offset, total_lines = 0, None
    while total_lines is None or offset < total_lines:
        response = client.get(
            "/api/v1/files/evicted",
            params={"chat_id": chat_id, "filename": ref, "offset": offset, "limit": _DRAWER_PAGE_LINES},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        total_lines = int(body["total_lines"])
        pages.append(str(body["content"]))
        offset += _DRAWER_PAGE_LINES
    return "".join(pages), total_lines


def _assistant_steps(client: TestClient, chat_id: str) -> list[dict[str, object]]:
    messages = client.get(f"/api/v1/chats/{chat_id}/messages").json()["data"]["messages"]
    assistant = [m for m in messages if m["role"] == "assistant"]
    return assistant[0]["metadata"].get("progressSteps", []) if assistant else []


@pytest.mark.integration
@pytest.mark.usefixtures("evicted_files_api")
def test_the_stored_copy_of_a_long_page_is_filed_on_the_web_fetch_step_alone(
    client: TestClient, scripted_model: ScriptedOpenAIEndpoint, page_url: str
) -> None:
    chat_id = f"wf-copy-{uuid.uuid4().hex[:8]}"

    turn = stream_agent_turn(client, chat_id, query=f"Read {page_url} and tell me its title.")

    assert turn.status == 200
    assert turn.of_type("error") == []
    assert turn.text == _ANSWER
    steps = wait_for(lambda: _assistant_steps(client, chat_id), lambda saved: any(step.get("evicted_file_ref") for step in saved))
    holders = [step for step in steps if step.get("evicted_file_ref")]
    assert [step["tool_name"] for step in holders] == [_WEB_FETCH], f"steps={steps}"
    assert _SHELL not in {step.get("tool_name") for step in steps}, "the stored copy added a shell step"
    (step,) = holders
    assert step["status"] == "success"
    assert "stdout" not in step, "a page is no terminal output: the saved message must not carry terminal text"

    # The call the step stands for is the call the model made.
    answering = _model_calls(scripted_model)[-1]
    asked = next(m for m in answering.messages if m.get("role") == "assistant" and m.get("tool_calls"))
    assert step["tool_call_id"] == asked["tool_calls"][0]["id"]

    # The model was told about the same file the step offers, and the file holds the whole page.
    told = _tool_text(answering)
    assert told is not None and step["evicted_file_ref"] in told
    copy, total_lines = _read_whole_copy(client, chat_id, str(step["evicted_file_ref"]))
    assert len(copy) == step["evicted_stored_chars"] > _MODEL_SHARE_CHARS
    assert total_lines == step["evicted_total_lines"]
    assert f"Paragraph {_PARAGRAPHS - 1}:" in copy, "the stored copy stops before the end of the page"
