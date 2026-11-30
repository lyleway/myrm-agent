"""A cache marker reaches only the APIs that read it: every other route sends the request it would send unmarked.

The Messages and Converse wires read a message-level marker. Every other wire reads none, and the route's own rule on
``cache_control`` only governs markers the caller wrote inside the content. The context pipeline decides from the model
name alone, so a Claude-named model on any route is marked: what the route sends must not depend on that.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from myrm_agent_harness.toolkits.llms.transport.profile import PROFILES

from .cache_marker_chain import marked_by_pipeline, marks_in, sent_request, tool_call
from .golden_matrix import BASE_URL, PROVIDERS
from .golden_recorder import Record

MARKER = {"type": "ephemeral", "ttl": "1h"}
# The providers whose wire builds its request from the message-level marker; every other one must ignore it.
READS_THE_MARKER = frozenset({"anthropic", "bedrock"})
RESPONSES: dict[str, object] = {"wire_protocol": "responses"}
GATEWAY: dict[str, object] = {"base_url": BASE_URL}
CLAUDE = "claude-sonnet-4-5-20991231"


@dataclass(frozen=True)
class Route:
    id: str
    model: str
    kwargs: dict[str, object] = field(default_factory=dict)
    reads_marker: bool = False


def _routes() -> list[Route]:
    """Every registered provider on its default and on a custom address, in each protocol it serves, then the rest."""
    routes: list[Route] = []
    for name, profile in PROFILES.items():
        model, extra = PROVIDERS[name]
        for custom_base in (False, True):
            if name == "azure" and not custom_base:  # no endpoint of its own
                continue
            kwargs = {**extra, **(GATEWAY if custom_base else {})}
            where = f"{name}-{'custom-base' if custom_base else 'default-base'}"
            routes.append(Route(where, model, kwargs, name in READS_THE_MARKER))
            if profile.responses:
                routes.append(Route(f"{where}-responses", model, {**kwargs, **RESPONSES}))
    # A model no provider claims is an OpenAI-compatible gateway that reaches whatever it fronts.
    routes.append(Route("fallback-gateway", "acme/model-x", GATEWAY))
    routes.append(Route("fallback-gateway-responses", "acme/model-x", {**GATEWAY, **RESPONSES}))
    # A gateway that speaks the Messages protocol is reached on the wire that reads the marker.
    routes.append(
        Route("messages-wire-gateway", "openai/some-model", {**GATEWAY, "wire_protocol": "anthropic_messages"}, True)
    )
    return routes


def _conversation(*, marked: bool) -> list[BaseMessage]:
    """A system prompt, a tool exchange and a closing user message, each carrying the marker when ``marked``."""
    messages: list[BaseMessage] = [
        SystemMessage(content="Be brief."),
        HumanMessage(content="read a"),
        AIMessage(content="", tool_calls=[tool_call("call_1")]),
        ToolMessage(content="a", tool_call_id="call_1"),
        HumanMessage(content="thanks"),
    ]
    if marked:
        for message in messages:
            message.additional_kwargs["cache_control"] = dict(MARKER)
    return messages


def test_every_registered_provider_is_in_the_matrix() -> None:
    assert set(PROFILES) <= set(PROVIDERS)


@pytest.mark.parametrize("route", _routes(), ids=lambda route: route.id)
async def test_a_marked_request_equals_the_unmarked_one_unless_the_wire_reads_the_marker(
    sent_requests: list[Record], route: Route
) -> None:
    plain = await sent_request(sent_requests, route.model, _conversation(marked=False), **route.kwargs)
    marked = await sent_request(sent_requests, route.model, _conversation(marked=True), **route.kwargs)

    assert (marked != plain) is route.reads_marker


CLAUDE_NAMED_ROUTES = [
    Route("gemini", f"gemini/{CLAUDE}"),
    Route("ollama", f"ollama/{CLAUDE}"),
    Route("openai-responses", f"openai/{CLAUDE}", RESPONSES),
    Route("openai-custom-base", f"openai/{CLAUDE}", GATEWAY),
    Route("azure", f"azure/{CLAUDE}", {**PROVIDERS["azure"][1], **GATEWAY}),
    Route("openrouter", f"openrouter/anthropic/{CLAUDE}"),
    Route("deepseek", f"deepseek/{CLAUDE}"),
    Route("unknown-gateway", f"acme/{CLAUDE}", GATEWAY),
]


@pytest.mark.parametrize("route", CLAUDE_NAMED_ROUTES, ids=lambda route: route.id)
async def test_a_claude_named_model_on_a_wire_that_ignores_markers_is_sent_none(
    sent_requests: list[Record], route: Route
) -> None:
    messages = await marked_by_pipeline(_conversation(marked=False), route.model)
    assert any("cache_control" in message.additional_kwargs for message in messages)

    record = await sent_request(sent_requests, route.model, messages, **route.kwargs)

    assert marks_in(record["body"]) == []
