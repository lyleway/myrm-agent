"""Unit tests: the scripted OpenAI-compatible endpoint answers chat (streamed with reasoning and a hold, or whole), tool-call replies and embeddings, and records what it is asked."""

from __future__ import annotations

import http.client
import json
import time
from collections.abc import Iterator

import pytest

from tests.support.scripted_openai_endpoint import MODEL_ID, ChatRequest, Reply, ScriptedOpenAIEndpoint


def _serve(reply: Reply) -> Iterator[ScriptedOpenAIEndpoint]:
    endpoint = ScriptedOpenAIEndpoint(lambda _request: reply)
    try:
        yield endpoint
    finally:
        endpoint.close()


def _connect(endpoint: ScriptedOpenAIEndpoint) -> http.client.HTTPConnection:
    host, port = endpoint.base_url.removeprefix("http://").removesuffix("/v1").split(":")
    return http.client.HTTPConnection(host, int(port), timeout=15)


def _open_stream(endpoint: ScriptedOpenAIEndpoint) -> http.client.HTTPResponse:
    body = json.dumps({"model": MODEL_ID, "stream": True, "messages": [{"role": "user", "content": "hi"}]})
    connection = _connect(endpoint)
    connection.request("POST", "/v1/chat/completions", body, {"content-type": "application/json"})
    return connection.getresponse()


def _post(endpoint: ScriptedOpenAIEndpoint, path: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
    """POST ``payload`` to ``path`` below the API root; the status and the decoded JSON body of the answer."""
    connection = _connect(endpoint)
    try:
        connection.request("POST", f"/v1{path}", json.dumps(payload), {"content-type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _ask(endpoint: ScriptedOpenAIEndpoint, messages: list[dict[str, object]], **extra: object) -> dict[str, object]:
    """A non-streamed chat request; the decoded completion."""
    status, completion = _post(endpoint, "/chat/completions", {"model": MODEL_ID, "messages": messages, **extra})
    assert status == 200
    return completion


def _next_delta(stream: http.client.HTTPResponse) -> dict[str, object]:
    """The delta of the next frame that has one (frames without choices and the closing ones are skipped)."""
    while line := stream.readline():
        text = line.decode().strip()
        if not text.startswith("data: ") or text == "data: [DONE]":
            continue
        choices = json.loads(text.removeprefix("data: ")).get("choices") or []
        if choices and choices[0].get("delta"):
            delta = choices[0]["delta"]
            assert isinstance(delta, dict)
            return delta
    raise AssertionError("the stream ended without another delta")


@pytest.fixture
def reasoning_then_answer() -> Iterator[ScriptedOpenAIEndpoint]:
    yield from _serve(Reply(text="done", reasoning="thinking it over"))


@pytest.fixture
def held_for_a_moment() -> Iterator[ScriptedOpenAIEndpoint]:
    yield from _serve(Reply(text="done", reasoning="thinking it over", hold_seconds=0.6))


@pytest.fixture
def held_for_long() -> Iterator[ScriptedOpenAIEndpoint]:
    yield from _serve(Reply(text="done", reasoning="thinking it over", hold_seconds=60.0))


@pytest.fixture
def answer_only() -> Iterator[ScriptedOpenAIEndpoint]:
    yield from _serve(Reply(text="done"))


@pytest.fixture
def tool_call_only() -> Iterator[ScriptedOpenAIEndpoint]:
    yield from _serve(Reply(tool_name="web_fetch_tool", tool_args={"url": "https://example.com"}))


def test_the_reasoning_of_a_reply_is_streamed_before_its_answer(reasoning_then_answer: ScriptedOpenAIEndpoint) -> None:
    stream = _open_stream(reasoning_then_answer)

    first = _next_delta(stream)
    second = _next_delta(stream)

    assert first.get("reasoning_content") == "thinking it over"
    assert "content" not in first
    assert second.get("content") == "done"


def test_a_held_reply_gives_its_reasoning_at_once_and_its_answer_after_the_hold(
    held_for_a_moment: ScriptedOpenAIEndpoint,
) -> None:
    started = time.monotonic()
    stream = _open_stream(held_for_a_moment)

    first = _next_delta(stream)
    reasoning_after = time.monotonic() - started
    second = _next_delta(stream)
    answer_after = time.monotonic() - started

    assert first.get("reasoning_content") == "thinking it over"
    assert reasoning_after < 0.5
    assert second.get("content") == "done"
    assert answer_after >= 0.6


def test_closing_the_endpoint_ends_a_hold(held_for_long: ScriptedOpenAIEndpoint) -> None:
    stream = _open_stream(held_for_long)
    assert _next_delta(stream).get("reasoning_content") == "thinking it over"
    closing_since = time.monotonic()

    held_for_long.close()
    answer = _next_delta(stream)

    assert answer.get("content") == "done"
    assert time.monotonic() - closing_since < 10.0


def test_a_reply_without_reasoning_streams_its_answer_first(answer_only: ScriptedOpenAIEndpoint) -> None:
    first = _next_delta(_open_stream(answer_only))

    assert first.get("content") == "done"
    assert "reasoning_content" not in first


_TOOL_CALL = {
    "id": "call_1",
    "type": "function",
    "function": {"name": "web_fetch_tool", "arguments": '{"url": "https://example.com"}'},
}


def test_a_streamed_tool_reply_carries_one_tool_call_and_no_text(tool_call_only: ScriptedOpenAIEndpoint) -> None:
    first = _next_delta(_open_stream(tool_call_only))

    assert first.get("content") is None
    assert first.get("tool_calls") == [{"index": 0, **_TOOL_CALL}]


def test_a_non_streamed_reply_is_one_completion_with_the_scripted_text(answer_only: ScriptedOpenAIEndpoint) -> None:
    completion = _ask(answer_only, [{"role": "user", "content": "hi"}])

    assert completion["object"] == "chat.completion"
    assert completion["choices"] == [{"index": 0, "message": {"role": "assistant", "content": "done"}, "finish_reason": "stop"}]


def test_a_non_streamed_tool_reply_is_one_completion_with_one_tool_call(tool_call_only: ScriptedOpenAIEndpoint) -> None:
    completion = _ask(tool_call_only, [{"role": "user", "content": "hi"}])

    assert completion["choices"] == [
        {
            "index": 0,
            "message": {"role": "assistant", "content": None, "tool_calls": [_TOOL_CALL]},
            "finish_reason": "tool_calls",
        }
    ]


def test_the_embeddings_endpoint_answers_one_vector_per_input(answer_only: ScriptedOpenAIEndpoint) -> None:
    status, listed = _post(answer_only, "/embeddings", {"model": MODEL_ID, "input": ["a", "b"]})
    _, single = _post(answer_only, "/embeddings", {"model": MODEL_ID, "input": "a"})

    assert status == 200
    assert listed["model"] == MODEL_ID
    data = listed["data"]
    single_data = single["data"]
    assert isinstance(data, list)
    assert isinstance(single_data, list)
    dimension = len(data[0]["embedding"])
    assert dimension > 0
    assert [(item["index"], len(item["embedding"])) for item in data] == [(0, dimension), (1, dimension)]
    assert [item["index"] for item in single_data] == [0]


def test_a_path_the_endpoint_does_not_serve_is_answered_with_404(answer_only: ScriptedOpenAIEndpoint) -> None:
    status, body = _post(answer_only, "/images/generations", {})

    assert status == 404
    assert body == {"error": "unsupported"}


def test_each_request_is_recorded_with_its_user_text_and_the_tools_it_offers(
    answer_only: ScriptedOpenAIEndpoint,
) -> None:
    offered = [{"type": "function", "function": {"name": "web_fetch_tool"}}]
    _ask(
        answer_only,
        [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": [{"type": "text", "text": "second"}, {"type": "text", "text": "part"}]},
        ],
        tools=offered,
    )
    _ask(answer_only, [{"role": "user", "content": "helper call"}])

    agent_call = answer_only.requests[0]
    assert [request.last_user_text for request in answer_only.requests] == ["second part", "helper call"]
    assert agent_call.tool_names == frozenset({"web_fetch_tool"})
    assert answer_only.calls_offering("web_fetch_tool") == [agent_call]
    assert answer_only.calls_offering("another_tool") == []


def test_a_conversation_without_a_user_message_has_no_user_text() -> None:
    request = ChatRequest(messages=[{"role": "tool", "content": "x"}], tool_names=frozenset())

    assert request.last_user_text == ""


def test_the_last_tool_text_is_what_the_newest_tool_message_says() -> None:
    messages: list[dict[str, object]] = [
        {"role": "tool", "content": "older"},
        {"role": "assistant", "content": "calling"},
        {"role": "tool", "content": [{"type": "text", "text": "newer"}]},
    ]

    assert ChatRequest(messages=messages[:1], tool_names=frozenset()).last_tool_text == "older"
    assert ChatRequest(messages=messages, tool_names=frozenset()).last_tool_text == '[{"type": "text", "text": "newer"}]'


def test_there_is_no_last_tool_text_until_a_tool_has_answered() -> None:
    request = ChatRequest(messages=[{"role": "user", "content": "hi"}], tool_names=frozenset())

    assert request.last_tool_text is None
