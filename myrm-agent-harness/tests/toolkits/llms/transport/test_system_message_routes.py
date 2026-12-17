"""A route that declares ``fold_system`` sends one system message; every other route sends the request it always sent.

The chat wires (OpenAI Chat Completions and Ollama) put each system message where the conversation has it, and a serving
engine's chat template may reject or drop one that is not first. The expectation table below is written from the rule of
the fold, not from the profile table, so a profile that gains or loses the rule fails here until the table says so.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from myrm_agent_harness.toolkits.llms.transport.profile import PROFILES

from .cache_marker_chain import marked_by_pipeline, sent_request, tool_call
from .golden_matrix import BASE_URL, PROVIDERS
from .golden_recorder import Record

# Providers whose chat endpoints sit behind engines that render a chat template, on any address; and the one that is
# folded only when the call goes to a custom address (a gateway, relay or self-hosted engine behind the vendor's name).
FOLDS_ON_ANY_ADDRESS = frozenset({"ollama", "lm_studio", "openrouter", "cerebras"})
FOLDS_ON_A_CUSTOM_ADDRESS = frozenset({"openai"})
# Only these wires carry a system message in its place; the others merge them into their own system field.
CHAT_WIRES = frozenset({"openai_chat", "ollama"})
RESPONSES: dict[str, object] = {"wire_protocol": "responses"}
GATEWAY: dict[str, object] = {"base_url": BASE_URL}
RELAY: dict[str, object] = {"base_url": "https://control-plane.example/llm-relay/v1"}
SYSTEM_TEXTS = ("MAIN-PROMPT", "MEMORY-BLOCK", "BOUNDARY-RULES", "CANARY-TOKEN", "WORKSPACE-RULES")
MAIN, MEMORY, BOUNDARY, CANARY, RULES = SYSTEM_TEXTS
IMAGE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}


@dataclass(frozen=True)
class Route:
    id: str
    model: str
    kwargs: dict[str, object] = field(default_factory=dict)
    folds: bool = False
    provider: str | None = None  # the registered profile the route resolves to; None for an unlisted endpoint


def _routes() -> list[Route]:
    routes: list[Route] = []
    for name, profile in PROFILES.items():
        model, extra = PROVIDERS[name]
        chat = profile.wire in CHAT_WIRES or name == "azure"
        for custom in (False, True):
            if name == "azure" and not custom:  # no endpoint of its own
                continue
            kwargs = {**extra, **(GATEWAY if custom else {})}
            folds = name in FOLDS_ON_ANY_ADDRESS or (name in FOLDS_ON_A_CUSTOM_ADDRESS and custom)
            where = f"{name}-{'custom' if custom else 'default'}"
            routes.append(Route(where, model, kwargs, folds and chat, name))
            if profile.responses:
                routes.append(Route(f"{where}-responses", model, {**kwargs, **RESPONSES}, False, name))
    routes.append(Route("unlisted-gateway", "acme/model-x", GATEWAY, True))
    for variant in ("openai_gpt5", "openai_o3"):
        model, extra = PROVIDERS[variant]
        routes.append(Route(f"{variant}-default", model, dict(extra), False, "openai"))
        routes.append(Route(f"{variant}-custom", model, {**extra, **GATEWAY}, True, "openai"))
    routes.append(Route("relay-shaped-openai", "openai/gpt-4o-mini", RELAY, True, "openai"))
    routes.append(Route("relay-shaped-openrouter", "openrouter/openai/gpt-oss-120b", RELAY, True, "openrouter"))
    return routes


def _shapes() -> dict[str, list[BaseMessage]]:
    first = [
        SystemMessage(MAIN),
        SystemMessage(MEMORY),
        HumanMessage("q1"),
        SystemMessage(BOUNDARY),
        SystemMessage(CANARY),
    ]
    return {
        "first_turn": first,
        "tool_turn": [
            *first,
            AIMessage("", tool_calls=[tool_call("call_1")]),
            ToolMessage("result", tool_call_id="call_1"),
        ],
        "next_user_turn": [*first, AIMessage("done"), HumanMessage("q2"), SystemMessage(RULES)],
        "inserted_mid_conversation": [
            SystemMessage(MAIN),
            HumanMessage("q1"),
            AIMessage("ok"),
            SystemMessage(RULES),
            HumanMessage("q2"),
        ],
        "user_message_with_an_image": [
            SystemMessage(MAIN),
            HumanMessage(content=[{"type": "text", "text": "look"}, IMAGE]),
            SystemMessage(BOUNDARY),
        ],
        "only_the_leading_system": [SystemMessage(MAIN), HumanMessage("q1")],
    }


def _messages_sent(request: Record) -> list[Mapping[str, object]]:
    body = request["body"]
    assert isinstance(body, dict)
    messages = body["messages"]
    assert isinstance(messages, list)
    return messages


def _roles(messages: Sequence[Mapping[str, object]]) -> list[str]:
    return [str(message["role"]) for message in messages]


def _joined_text(content: object) -> str:
    """The text of a message as the wires send it: its text parts are joined with nothing between them."""
    if isinstance(content, str):
        return content
    assert isinstance(content, list)
    return "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))


def _without_fold(route: Route, monkeypatch: pytest.MonkeyPatch) -> None:
    """Register the route's profile with its fold turned off, so the caller can send the same request unfolded and compare."""
    if route.provider is not None:
        monkeypatch.setitem(
            PROFILES, route.provider, dataclasses.replace(PROFILES[route.provider], fold_system="never")
        )


def test_every_registered_provider_is_in_the_matrix() -> None:
    assert set(PROFILES) <= set(PROVIDERS)


@pytest.mark.parametrize("shape", list(_shapes()))
@pytest.mark.parametrize("route", _routes(), ids=lambda route: route.id)
async def test_only_the_declared_routes_fold(
    sent_requests: list[Record], monkeypatch: pytest.MonkeyPatch, route: Route, shape: str
) -> None:
    messages = _shapes()[shape]
    request = await sent_request(sent_requests, route.model, messages, **route.kwargs)
    with monkeypatch.context() as unfolded:
        _without_fold(route, unfolded)
        before = await sent_request(sent_requests, route.model, messages, **route.kwargs)
    later_systems = sum(isinstance(m, SystemMessage) for m in messages[1:])

    if not route.folds or not later_systems:
        assert request["body"] == before["body"]
        assert request["url"] == before["url"]
        return

    sent_messages = _messages_sent(request)
    roles = _roles(sent_messages)
    assert roles.count("system") == 1
    assert roles[0] == "system"
    sent = json.dumps(sent_messages, ensure_ascii=False)
    unfolded_text = json.dumps(_messages_sent(before), ensure_ascii=False)
    for text in (t for t in SYSTEM_TEXTS if t in unfolded_text):
        assert text in sent
    # The wires join the text parts of a message with nothing between: each folded text must still sit between blank
    # lines, never glued to the user's own words.
    for message in sent_messages[1:]:
        flat = _joined_text(message["content"])
        for text in SYSTEM_TEXTS:
            at = flat.find(text)
            if at >= 0:
                assert flat[:at] == "" or flat[:at].endswith("\n\n"), flat
                assert flat[at + len(text) :] == "" or flat[at + len(text) :].startswith("\n\n"), flat


async def test_a_claude_named_openrouter_model_is_folded_though_the_pipeline_marked_its_messages(
    sent_requests: list[Record],
) -> None:
    """The pipeline marks by model name; the message-level marker is for the Messages wire and never blocks the fold."""
    model = "openrouter/anthropic/claude-sonnet-4.5"
    marked = await marked_by_pipeline(_shapes()["first_turn"], model)
    assert any("cache_control" in message.additional_kwargs for message in marked)

    request = await sent_request(sent_requests, model, marked)

    assert _roles(_messages_sent(request)).count("system") == 1
