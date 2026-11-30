"""Prompt-cache markers an endpoint refuses: judged, stripped, retried once and not sent there again.

The judgement runs on failures built the way the transport raises them. The retry runs through the real loops of
all four entry points of TransportChatModel (sync/async x non-stream/stream); only the provider client is faked.
The contract under test:

- an HTTP 400 that refuses the marker itself costs one retry with every marker removed and nothing else changed;
- a refusal of anything else (an empty text block, the breakpoint count, a ttl, another field) is not decided here;
- the endpoint that refused is not sent markers again until the memory expires; other endpoints still are;
- nothing is retried once the consumer has received streamed output.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from myrm_agent_harness.toolkits.llms import capability_learner
from myrm_agent_harness.toolkits.llms.adapters.chat_model import TransportChatModel
from myrm_agent_harness.toolkits.llms.adapters.chat_model.cache_marker_recovery import (
    CAPABILITY_REJECTS_CACHE_CONTROL,
    drop_refused_cache_markers,
    is_cache_marker_rejection,
    recover_cache_markers,
    strip_cache_markers,
)
from myrm_agent_harness.toolkits.llms.capability_learner import get_capability_learner
from myrm_agent_harness.toolkits.llms.transport import LLMHTTPError
from tests.support.output_cap_harness import (
    ASYNC_PATHS,
    MODEL,
    SYNC_PATHS,
    async_stream,
    bad_request,
    build_model,
    run_async,
    run_sync,
    success,
    sync_stream,
)
from tests.support.provider_errors import provider_error

EPHEMERAL = {"type": "ephemeral"}
GATEWAY = "https://gateway.test/v1"
REFUSAL = "messages.0.cache_control: Extra inputs are not permitted"
MARKED: list[BaseMessage] = [
    SystemMessage(content="rules", additional_kwargs={"cache_control": EPHEMERAL}),
    HumanMessage(content="hi", additional_kwargs={"cache_control": EPHEMERAL}),
]
UNMARKED: list[BaseMessage] = [SystemMessage(content="rules"), HumanMessage(content="hi")]
ALL_PATHS = (*SYNC_PATHS, *ASYNC_PATHS)


@pytest.fixture(autouse=True)
def _fresh_capability_memory() -> Iterator[None]:
    """The refusal memory is process-wide; every test starts and ends with it empty."""
    get_capability_learner().clear()
    yield
    get_capability_learner().clear()


def _marked_dicts() -> list[dict[str, object]]:
    return [{"role": "user", "content": "hi", "cache_control": dict(EPHEMERAL)}]


class TestJudgement:
    @pytest.mark.parametrize(
        ("provider", "body"),
        [
            pytest.param(
                "anthropic",
                {
                    "type": "error",
                    "error": {
                        "type": "invalid_request_error",
                        "message": "messages.0.content.0.text.cache_control: Extra inputs are not permitted",
                    },
                },
                id="anthropic-strict-decoder",
            ),
            pytest.param(
                "openai",
                {
                    "error": {
                        "message": "Unknown parameter: 'messages[0].cache_control'.",
                        "type": "invalid_request_error",
                        "code": "unknown_parameter",
                    }
                },
                id="unknown-parameter",
            ),
            pytest.param(
                "openai",
                {"error": {"message": "Unrecognized request argument supplied: cache_control"}},
                id="unrecognized-argument",
            ),
            pytest.param(
                "bedrock",
                {"message": "This model doesn't support the cachePoint field. Remove it and try again."},
                id="bedrock-cache-point",
            ),
            pytest.param("openai", "400 Bad Request: field cache_control is not allowed", id="plain-text-body"),
        ],
    )
    def test_an_endpoint_refusing_the_marker_is_recognised(self, provider: str, body: object) -> None:
        assert is_cache_marker_rejection(provider_error(provider, 400, body))

    @pytest.mark.parametrize(
        ("status", "body"),
        [
            pytest.param(400, "messages: roles must alternate between user and assistant", id="unrelated-400"),
            pytest.param(
                400,
                "messages.0.content.0.text: cache_control cannot be set for empty text blocks",
                id="empty-text",
            ),
            pytest.param(
                400,
                "messages.0.content.0.text: cache_control is not allowed on empty text blocks",
                id="empty-text-in-refusal-wording",
            ),
            pytest.param(
                400,
                "A maximum of 4 blocks with cache_control may be provided. Found 5.",
                id="breakpoint-count-limit",
            ),
            pytest.param(
                400,
                "a ttl='1h' cache_control block must not come after a ttl='5m' cache_control block",
                id="ttl-ordering",
            ),
            pytest.param(
                400,
                "messages.0.content.0.cache_control.ephemeral.ttl: Input should be '5m' or '1h'",
                id="ttl-value",
            ),
            pytest.param(
                400,
                "invalid_request_error: cache_control.type: Input should be 'ephemeral'",
                id="type-value",
            ),
            pytest.param(401, "cache_control is not permitted for this key", id="not-a-400"),
            pytest.param(500, "cache_control unsupported", id="server-fault"),
        ],
    )
    def test_any_other_failure_is_left_to_propagate(self, status: int, body: str) -> None:
        assert not is_cache_marker_rejection(provider_error("anthropic", status, body))

    def test_a_failure_without_an_http_status_is_left_to_propagate(self) -> None:
        assert not is_cache_marker_rejection(RuntimeError(REFUSAL))


class TestStrip:
    def test_markers_at_both_levels_go_and_the_conversations_own_parts_stay(self) -> None:
        part = {"type": "text", "text": "a", "cache_control": dict(EPHEMERAL)}
        message_dicts: list[dict[str, object]] = [
            {"role": "system", "content": "rules", "cache_control": dict(EPHEMERAL)},
            {"role": "user", "content": [part, {"type": "text", "text": "b"}]},
        ]

        assert strip_cache_markers(message_dicts) == 2

        assert message_dicts == [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]},
        ]
        assert part == {"type": "text", "text": "a", "cache_control": EPHEMERAL}

    def test_a_message_without_markers_is_left_as_it_is(self) -> None:
        content = [{"type": "text", "text": "x"}]
        message: dict[str, object] = {"role": "user", "content": content}

        assert strip_cache_markers([message]) == 0
        assert message["content"] is content


class TestMemory:
    def test_a_refusal_is_remembered_for_that_endpoint_only(self) -> None:
        refused = _marked_dicts()

        assert recover_cache_markers(bad_request(REFUSAL), refused, model=MODEL, base_url=GATEWAY)
        assert "cache_control" not in refused[0]
        assert get_capability_learner().get(f"{MODEL}@{GATEWAY}", CAPABILITY_REJECTS_CACHE_CONTROL) is True

        same_endpoint = _marked_dicts()
        drop_refused_cache_markers(same_endpoint, model=MODEL, base_url=f"{GATEWAY.upper()}/")
        assert "cache_control" not in same_endpoint[0]

        other_gateway, other_model = _marked_dicts(), _marked_dicts()
        drop_refused_cache_markers(other_gateway, model=MODEL, base_url="https://other.test/v1")
        drop_refused_cache_markers(other_model, model="openai/other-model", base_url=GATEWAY)
        assert other_gateway[0]["cache_control"] == EPHEMERAL
        assert other_model[0]["cache_control"] == EPHEMERAL

    def test_the_memory_expires_so_an_endpoint_that_adds_caching_is_asked_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recover_cache_markers(bad_request(REFUSAL), _marked_dicts(), model=MODEL, base_url=GATEWAY)
        assert get_capability_learner().size() == 1

        monkeypatch.setattr(capability_learner, "time", SimpleNamespace(monotonic=lambda: float("inf")))
        later = _marked_dicts()
        drop_refused_cache_markers(later, model=MODEL, base_url=GATEWAY)

        assert later[0]["cache_control"] == EPHEMERAL

    def test_a_request_without_markers_is_neither_retried_nor_remembered(self) -> None:
        unmarked: list[dict[str, object]] = [{"role": "user", "content": "hi"}]

        assert not recover_cache_markers(bad_request(REFUSAL), unmarked, model=MODEL, base_url=GATEWAY)
        assert get_capability_learner().size() == 0

    def test_any_other_failure_keeps_the_markers_and_remembers_nothing(self) -> None:
        refused = _marked_dicts()
        unrelated = bad_request("messages: text content blocks must be non-empty")

        assert not recover_cache_markers(unrelated, refused, model=MODEL, base_url=GATEWAY)
        assert refused[0]["cache_control"] == EPHEMERAL
        assert get_capability_learner().size() == 0


class _Provider:
    """The provider client of one model: scripted outcomes, and the JSON of the messages each call carried.

    The messages are written down when the call is made: the retry strips the very dicts the first call received.
    """

    def __init__(self, model: TransportChatModel, path: str, *outcomes: object) -> None:
        self.messages: list[str] = []
        self.other_arguments: list[dict[str, object]] = []
        self._outcomes = [success(path) if outcome == "ok" else outcome for outcome in outcomes]
        client = model.client
        assert isinstance(client, MagicMock)
        if path in ASYNC_PATHS:
            client.acompletion = AsyncMock(side_effect=self._respond)
        else:
            client.completion = MagicMock(side_effect=self._respond)

    def _respond(self, *, messages: list[dict[str, object]], **arguments: object) -> object:
        self.messages.append(json.dumps(messages, default=str))
        self.other_arguments.append(arguments)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    @property
    def markers_per_call(self) -> list[int]:
        return [sent.count('"cache_control"') for sent in self.messages]


async def _run(model: TransportChatModel, path: str, messages: list[BaseMessage]) -> str:
    if path in ASYNC_PATHS:
        return await run_async(model, path, messages)
    return run_sync(model, path, messages)


def _broken_stream(path: str) -> object:
    """A stream that delivers one chunk and then fails with the marker refusal."""
    make = sync_stream if path == "stream" else async_stream
    return make(fail_with=bad_request(REFUSAL), after=1)


class TestRetryLoops:
    @pytest.mark.parametrize("path", ALL_PATHS)
    async def test_a_refused_request_is_retried_once_with_only_the_markers_removed(self, path: str) -> None:
        model = build_model()
        provider = _Provider(model, path, bad_request(REFUSAL), "ok")

        assert await _run(model, path, MARKED) == "ok"

        assert provider.markers_per_call == [2, 0]
        first, second = (json.loads(sent) for sent in provider.messages)
        assert [{key: value for key, value in message.items() if key != "cache_control"} for message in first] == second
        assert provider.other_arguments[0] == provider.other_arguments[1]
        assert [message.additional_kwargs for message in MARKED] == [{"cache_control": EPHEMERAL}] * 2

    @pytest.mark.parametrize("path", ALL_PATHS)
    async def test_the_endpoint_that_refused_is_sent_no_markers_again(self, path: str) -> None:
        refused = build_model()
        _Provider(refused, path, bad_request(REFUSAL), "ok")
        await _run(refused, path, MARKED)

        later = build_model()
        provider = _Provider(later, path, "ok")
        await _run(later, path, MARKED)

        assert provider.markers_per_call == [0]

    @pytest.mark.parametrize("path", ALL_PATHS)
    async def test_a_refusal_of_something_else_is_not_retried(self, path: str) -> None:
        model = build_model()
        provider = _Provider(model, path, bad_request("messages: roles must alternate between user and assistant"))

        with pytest.raises(LLMHTTPError):
            await _run(model, path, MARKED)

        assert provider.markers_per_call == [2]

    @pytest.mark.parametrize("path", ALL_PATHS)
    async def test_a_request_without_markers_is_not_retried(self, path: str) -> None:
        model = build_model()
        provider = _Provider(model, path, bad_request(REFUSAL))

        with pytest.raises(LLMHTTPError):
            await _run(model, path, UNMARKED)

        assert provider.markers_per_call == [0]

    @pytest.mark.parametrize("path", ("stream", "astream"))
    async def test_nothing_is_retried_once_streamed_output_reached_the_consumer(self, path: str) -> None:
        model = build_model()
        provider = _Provider(model, path, _broken_stream(path), "ok")

        with pytest.raises(LLMHTTPError):
            await _run(model, path, MARKED)

        assert provider.markers_per_call == [2]
