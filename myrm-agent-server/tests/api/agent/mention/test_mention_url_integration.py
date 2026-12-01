"""A pasted @url reaches the model as a pointer, and web_fetch_tool alone reads the page it names.

Real app, real agent, real web_fetch tool reading a page served on loopback. Only the model is scripted (a localhost
OpenAI-compatible endpoint): it follows the pointer in the message with one web_fetch_tool call, then answers.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.scripted_model import scripted_model_environment, stream_agent_turn
from tests.support.loopback_origin import LoopbackOrigin, page
from tests.support.scripted_openai_endpoint import ChatRequest, Reply, ScriptedOpenAIEndpoint

_WEB_FETCH = "web_fetch_tool"
_FACT = "ZEBRA-7731"
_ANSWER = "The page says the vault code is ZEBRA-7731 【1】."
# Enough running text for the static page to count as a readable article, so the read stays on the first fetch level.
_FILLER = "".join(f"<p>Paragraph {n}: the quick brown fox jumps over the lazy dog, again and again.</p>\n" for n in range(60))


@pytest.fixture
def origin() -> Iterator[LoopbackOrigin]:
    server = LoopbackOrigin()
    body = (
        f"<html><head><title>Vault</title></head><body><h1>Vault</h1>\n{_FILLER}<p>The vault code is {_FACT}.</p></body></html>"
    )
    server.routes["/vault"] = page(body)
    yield server
    server.close()


@pytest.fixture
def hits_at_the_first_model_call() -> list[str]:
    """The paths the origin had been asked for when the agent's first model call arrived."""
    return []


@pytest.fixture
def scripted_model(
    origin: LoopbackOrigin,
    hits_at_the_first_model_call: list[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mock_load_user_configs: AsyncMock,
) -> Iterator[ScriptedOpenAIEndpoint]:
    def script(request: ChatRequest) -> Reply:
        if _WEB_FETCH not in request.tool_names:
            return Reply(text="ok")
        if request.last_tool_text is None:
            hits_at_the_first_model_call.extend(origin.hits)
            return Reply(
                tool_name=_WEB_FETCH, tool_args={"urls": [origin.url("/vault")], "reason": "the user pasted this address"}
            )
        return Reply(text=_ANSWER)

    endpoint = ScriptedOpenAIEndpoint(script)
    with scripted_model_environment(endpoint, monkeypatch, tmp_path, mock_load_user_configs):
        yield endpoint
    endpoint.close()


@pytest.mark.integration
def test_the_page_is_read_by_the_fetch_tool_after_the_model_asks_and_never_sits_in_the_message(
    client: TestClient,
    scripted_model: ScriptedOpenAIEndpoint,
    origin: LoopbackOrigin,
    hits_at_the_first_model_call: list[str],
) -> None:
    url = origin.url("/vault")
    reference = {"type": "url", "url": url, "label": f"@url:{url}"}

    turn = stream_agent_turn(
        client, f"url-mention-{uuid.uuid4().hex[:8]}", query="What does this page say?", mention_references=[reference]
    )

    assert turn.status == 200
    assert turn.of_type("error") == []
    assert turn.text == _ANSWER

    first, answering = scripted_model.calls_offering(_WEB_FETCH)[0], scripted_model.calls_offering(_WEB_FETCH)[-1]
    # The message names the page and sends the model to the tool; nothing was read to build it.
    assert url in first.last_user_text
    assert "Read it with web_fetch_tool" in first.last_user_text
    assert hits_at_the_first_model_call == []
    assert _FACT not in first.last_user_text

    # The one read is the tool's: the page comes back as a tool result, behind the untrusted-data boundary, and the
    # user's own turn still does not carry it when the model answers.
    assert set(origin.hits) == {"/vault"}
    told = answering.last_tool_text
    assert told is not None and _FACT in told
    assert "UNTRUSTED_DATA" in told
    assert _FACT not in answering.last_user_text
