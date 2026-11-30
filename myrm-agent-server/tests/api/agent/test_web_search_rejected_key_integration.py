"""A search key the provider refuses ends the model's searching, not only the call that met the refusal.

Real app, real agent, real web_search tool and Brave adapter talking HTTP to a provider on loopback, real
persistence. Only the model is scripted (a localhost OpenAI-compatible endpoint) and the provider is a stand-in that
refuses the key the way Brave refuses one it does not accept.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.scripted_model import scripted_model_environment, stream_agent_turn, wait_for
from tests.support.refusing_search_provider import KEY, RefusingSearchProvider, route_search_through
from tests.support.scripted_openai_endpoint import ChatRequest, Reply, ScriptedOpenAIEndpoint

_SEARCH = "web_search_tool"
_ANSWER = "Search is unavailable, so I cannot tell you today's headline."


def _texts(request: ChatRequest, role: str) -> list[str]:
    """What the conversation of ``request`` holds from ``role`` (``tool``: each call's result), oldest first."""
    return [
        content if isinstance(content, str) else json.dumps(content)
        for message in request.messages
        if message.get("role") == role
        for content in [message.get("content")]
    ]


def _script(request: ChatRequest) -> Reply:
    """Search for the headline, and search once more when told it failed: a model does not take one refusal for the last word."""
    if _SEARCH not in request.tool_names:
        return Reply(text="ok")
    attempts = len(_texts(request, "tool"))
    if attempts < 2:
        questions = [f"today's top technology headline, attempt {attempts + 1}"]
        return Reply(tool_name=_SEARCH, tool_args={"questions": questions, "reason": "the user asked for the headline"})
    return Reply(text=_ANSWER)


@pytest.fixture
def provider() -> Iterator[RefusingSearchProvider]:
    with RefusingSearchProvider() as running:
        yield running


@pytest.fixture
def scripted_model(
    provider: RefusingSearchProvider, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mock_load_user_configs: AsyncMock
) -> Iterator[ScriptedOpenAIEndpoint]:
    endpoint = ScriptedOpenAIEndpoint(_script)
    with scripted_model_environment(endpoint, monkeypatch, tmp_path, mock_load_user_configs):
        route_search_through(mock_load_user_configs.return_value, provider)
        yield endpoint
    endpoint.close()


def _search_steps(client: TestClient, chat_id: str) -> list[dict[str, object]]:
    messages = client.get(f"/api/v1/chats/{chat_id}/messages").json()["data"]["messages"]
    assistant = [m for m in messages if m["role"] == "assistant"]
    steps = assistant[0]["metadata"].get("progressSteps", []) if assistant else []
    return [step for step in steps if step.get("tool_name") == _SEARCH]


@pytest.mark.integration
def test_a_search_key_the_provider_refuses_ends_the_models_searching(
    client: TestClient, scripted_model: ScriptedOpenAIEndpoint, provider: RefusingSearchProvider
) -> None:
    chat_id = f"ws-key-{uuid.uuid4().hex[:8]}"

    turn = stream_agent_turn(client, chat_id, query="What is today's top technology headline?")

    assert turn.status == 200
    assert turn.of_type("error") == []
    assert _ANSWER in turn.text

    # The first search reached the provider once, with the key the user saved: it was not retried, and the model's
    # second search never left the machine.
    assert provider.tokens == [KEY]

    model_calls = [request for request in scripted_model.requests if _SEARCH in request.tool_names]
    refused, blocked = _texts(model_calls[-1], "tool")
    # The refusal is put down to the credential, and the second search is turned away without a request.
    assert "authentication failed" in refused, refused
    assert "blocked by circuit breaker" in blocked, blocked
    # Between the two searches the environment tells the model, in so many words, that search cannot work.
    told_by_environment = [text for request in model_calls for text in _texts(request, "user") if "[SYSTEM_ENFORCED]" in text]
    assert any("Search tools are currently unavailable" in text for text in told_by_environment), told_by_environment

    steps = wait_for(lambda: _search_steps(client, chat_id), lambda saved: len(saved) == 2)
    assert [step["status"] for step in steps] == ["error", "error"], f"steps={steps}"
