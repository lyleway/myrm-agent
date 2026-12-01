"""Unit tests: the scripted OpenAI-compatible endpoint streams a reply's reasoning before its answer and can hold the stream open."""

from __future__ import annotations

import http.client
import json
import time
from collections.abc import Iterator

import pytest

from tests.support.scripted_openai_endpoint import MODEL_ID, Reply, ScriptedOpenAIEndpoint


def _serve(reply: Reply) -> Iterator[ScriptedOpenAIEndpoint]:
    endpoint = ScriptedOpenAIEndpoint(lambda _request: reply)
    try:
        yield endpoint
    finally:
        endpoint.close()


def _open_stream(endpoint: ScriptedOpenAIEndpoint) -> http.client.HTTPResponse:
    host, port = endpoint.base_url.removeprefix("http://").removesuffix("/v1").split(":")
    connection = http.client.HTTPConnection(host, int(port), timeout=15)
    body = json.dumps({"model": MODEL_ID, "stream": True, "messages": [{"role": "user", "content": "hi"}]})
    connection.request("POST", "/v1/chat/completions", body, {"content-type": "application/json"})
    return connection.getresponse()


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
