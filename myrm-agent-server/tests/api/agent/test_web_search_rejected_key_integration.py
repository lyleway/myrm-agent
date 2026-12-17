"""A search key the provider refuses ends the model's searching for the turn, and nothing the user set right.

Real app, real agent, real web_search tool and Brave adapter talking HTTP to providers on loopback, real persistence.
Only the model is scripted (a localhost OpenAI-compatible endpoint) and the providers are stand-ins: one refuses the
key the way Brave refuses one it does not accept, one serves.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.scripted_model import scripted_model_environment, stream_agent_turn, wait_for
from tests.support.scripted_openai_endpoint import ChatRequest, Reply, ScriptedOpenAIEndpoint
from tests.support.search_provider_standins import (
    KEY,
    SERVED_KEY,
    SERVED_TITLE,
    RefusingSearchProvider,
    ServingSearchProvider,
    route_search_through,
)

_SEARCH = "web_search_tool"
_ANSWER = "Search is unavailable, so I cannot tell you today's headline."
_SERVED_ANSWER = "Here is today's headline."
_ASK = "What is today's top technology headline?"
_FIRST_TURN = f"[turn 1] {_ASK}"
_SECOND_TURN = f"[turn 2] I fixed my search key. {_ASK}"
_REFUSED = "authentication failed"
_BLOCKED = "blocked by circuit breaker"
_UNAVAILABLE = "Search tools are currently unavailable"
# The marker the test puts in front of each question it sends, and the rest of that line.
_QUESTION = re.compile(r"^\[turn \d+\].*$", re.MULTILINE)


def _text(content: object) -> str:
    return content if isinstance(content, str) else json.dumps(content)


def _texts(request: ChatRequest, role: str) -> list[str]:
    """What the conversation of ``request`` holds from ``role`` (``tool``: each call's result), oldest first."""
    return [_text(message.get("content")) for message in request.messages if message.get("role") == role]


def _question_of(message: dict[str, object]) -> str:
    """The question of the user that ``message`` carries; empty for any other message, notes in the user's name included.

    The scripted endpoint is a compatible endpoint (its base URL is not the provider's own), and a route to one sends a
    single system message: the notes the agent keeps in system messages beside the question are merged into the user's
    message, ahead of the question or behind it. The question therefore starts a line of the message, not the message.
    """
    if message.get("role") != "user":
        return ""
    found = _QUESTION.search(_text(message.get("content")))
    return found.group(0) if found else ""


def _question_index(request: ChatRequest) -> int:
    """Where the user's latest question stands in the conversation of ``request``; -1 when there is none."""
    return max((i for i, message in enumerate(request.messages) if _question_of(message)), default=-1)


def _since_question(request: ChatRequest, role: str) -> list[str]:
    """What ``role`` said after the user's latest question, oldest first."""
    after = request.messages[_question_index(request) + 1 :]
    return [_text(message.get("content")) for message in after if message.get("role") == role]


def _held_while_answering(endpoint: ScriptedOpenAIEndpoint, question: str) -> ChatRequest:
    """The fullest conversation the model had, with search at hand, about ``question``: its last request of that turn.

    The model is asked more than once per turn, and again after it for background work, so the last request the
    endpoint saw is not the turn's last.
    """
    held = [
        request
        for request in endpoint.requests
        if _SEARCH in request.tool_names
        and (asked := _question_index(request)) >= 0
        and _question_of(request.messages[asked]).startswith(question)
    ]
    return max(held, key=lambda request: len(request.messages))


def _script(request: ChatRequest) -> Reply:
    """Search for the headline, and search once more when told it failed: a model does not take one refusal for the last word."""
    if _SEARCH not in request.tool_names:
        return Reply(text="ok")
    attempts = len(_texts(request, "tool"))
    if attempts < 2:
        questions = [f"today's top technology headline, attempt {attempts + 1}"]
        return Reply(tool_name=_SEARCH, tool_args={"questions": questions, "reason": "the user asked for the headline"})
    return Reply(text=_ANSWER)


def _script_once_per_question(request: ChatRequest) -> Reply:
    """Search once for each question of the user, then answer: the model of a user who asks again after fixing the key."""
    if _SEARCH not in request.tool_names:
        return Reply(text="ok")
    if not _since_question(request, "tool"):
        return Reply(tool_name=_SEARCH, tool_args={"questions": [_ASK], "reason": "the user asked for the headline"})
    return Reply(text=_SERVED_ANSWER)


@pytest.fixture
def provider() -> Iterator[RefusingSearchProvider]:
    with RefusingSearchProvider() as running:
        yield running


@pytest.fixture
def serving() -> Iterator[ServingSearchProvider]:
    with ServingSearchProvider() as running:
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


@pytest.fixture
def model_searching_once_per_question(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mock_load_user_configs: AsyncMock
) -> Iterator[ScriptedOpenAIEndpoint]:
    endpoint = ScriptedOpenAIEndpoint(_script_once_per_question)
    with scripted_model_environment(endpoint, monkeypatch, tmp_path, mock_load_user_configs):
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
    refused, blocked = _texts(max(model_calls, key=lambda request: len(request.messages)), "tool")
    # The refusal is put down to the credential, and the second search is turned away without a request.
    assert _REFUSED in refused, refused
    assert _BLOCKED in blocked, blocked
    # Between the two searches the environment tells the model, in so many words, that search cannot work.
    told_by_environment = [text for request in model_calls for text in _texts(request, "user") if "[SYSTEM_ENFORCED]" in text]
    assert any(_UNAVAILABLE in text for text in told_by_environment), told_by_environment

    steps = wait_for(lambda: _search_steps(client, chat_id), lambda saved: len(saved) == 2)
    assert [step["status"] for step in steps] == ["error", "error"], f"steps={steps}"


@pytest.mark.integration
def test_a_refused_key_hands_the_search_to_the_users_next_provider(
    client: TestClient,
    model_searching_once_per_question: ScriptedOpenAIEndpoint,
    provider: RefusingSearchProvider,
    serving: ServingSearchProvider,
    mock_load_user_configs: AsyncMock,
) -> None:
    """The user's chain is the refusing provider first and a working one behind it: the search is served, not failed."""
    route_search_through(mock_load_user_configs.return_value, provider, serving)

    turn = stream_agent_turn(client, f"ws-chain-{uuid.uuid4().hex[:8]}", query=_FIRST_TURN)

    assert turn.status == 200
    assert turn.of_type("error") == []
    assert _SERVED_ANSWER in turn.text
    # Each provider was asked once, with its own key; the one behind the refusal answered.
    assert provider.tokens == [KEY]
    assert serving.tokens == [SERVED_KEY]
    [result] = _since_question(_held_while_answering(model_searching_once_per_question, _FIRST_TURN), "tool")
    assert SERVED_TITLE in result, result
    assert _REFUSED not in result and _BLOCKED not in result, result


@pytest.mark.integration
def test_a_search_key_that_was_refused_works_again_once_the_user_fixes_it(
    client: TestClient,
    model_searching_once_per_question: ScriptedOpenAIEndpoint,
    provider: RefusingSearchProvider,
    serving: ServingSearchProvider,
    mock_load_user_configs: AsyncMock,
) -> None:
    """The refusal stops the turn that met it only: after the user saves a working key, the next message in the same chat is served."""
    chat_id = f"ws-fixed-{uuid.uuid4().hex[:8]}"
    route_search_through(mock_load_user_configs.return_value, provider)

    first = stream_agent_turn(client, chat_id, query=_FIRST_TURN)

    assert first.status == 200
    refused, *_ = _since_question(_held_while_answering(model_searching_once_per_question, _FIRST_TURN), "tool")
    assert _REFUSED in refused, refused
    assert provider.tokens == [KEY]

    route_search_through(mock_load_user_configs.return_value, serving)
    second = stream_agent_turn(client, chat_id, query=_SECOND_TURN)

    assert second.status == 200
    assert second.of_type("error") == []
    # The second question went to the provider the user saved after the refusal, and nothing of the first turn's
    # refusal reached the model again: no circuit breaker, no environment note that search cannot work.
    assert provider.tokens == [KEY]
    assert serving.tokens == [SERVED_KEY]
    last = _held_while_answering(model_searching_once_per_question, _SECOND_TURN)
    [result] = _since_question(last, "tool")
    assert SERVED_TITLE in result, result
    assert _REFUSED not in result and _BLOCKED not in result, result
    assert not any(_UNAVAILABLE in text for text in _since_question(last, "user")), _since_question(last, "user")
