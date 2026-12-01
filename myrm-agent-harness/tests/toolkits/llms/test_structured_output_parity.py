"""A structured answer is asked for, and read back, the same way whichever chat model the caller holds.

A single key, a key pool, privacy routing and the fallback wrapper all put the model in JSON mode (unless the model
rejects it), end the last human message with the reply contract, settle an empty answer and parse strictly, so a
caller gets the same request and the same result however many keys or routes the user has. The real model stack runs
here against a transport double, and the tests compare what reaches the provider and what comes back.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.output_parsers import PydanticOutputParser
from pydantic import BaseModel, Field

from myrm_agent_harness.core.security.types import PrivacyRoutingConfig, SensitivityLevel
from myrm_agent_harness.toolkits.llms.core.credential_pool import CredentialPool, CredentialPoolStrategy
from myrm_agent_harness.toolkits.llms.core.key_pool_llm import KeyPoolLLM
from myrm_agent_harness.toolkits.llms.core.llm import TransportChatModel
from myrm_agent_harness.toolkits.llms.fallback import ManagedLLM
from myrm_agent_harness.toolkits.llms.routing.privacy_routing import PrivacyRoutingModel
from myrm_agent_harness.toolkits.llms.transport import LLMTransport
from myrm_agent_harness.toolkits.llms.transport.client import Messages
from myrm_agent_harness.toolkits.llms.utils.model_kwargs import get_unsupported_models

_TAKES_RESPONSE_FORMAT = "gpt-4o"
_REJECTS_RESPONSE_FORMAT = get_unsupported_models()[0]
_TRACKER_PATCH = "myrm_agent_harness.core.security.guards.privacy_tracker.get_privacy_tracker"
_VALID_REPLY = json.dumps({"decision": "allow", "reason": "ok"})


class Verdict(BaseModel):
    decision: Literal["allow", "deny"] = Field(description="The decision")
    reason: str = Field(description="Why")


@dataclass
class Note:
    text: str


_CONTRACT = PydanticOutputParser(pydantic_object=Verdict).get_format_instructions()
_MESSAGES = [SystemMessage(content="rules"), HumanMessage(content="question")]


def _says(content: str, reasoning: str | None = None) -> dict[str, object]:
    """A provider message: the answer, and optionally what the model reasoned."""
    message: dict[str, object] = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    return message


class _RateLimitError(Exception):
    """The provider's HTTP 429, carrying the status the key pool rotates on."""

    status_code = 429


class _ProviderDouble(LLMTransport):
    """Records every provider request and answers with ``answers`` in turn (the last one again and again).

    Keys in ``rate_limited`` answer HTTP 429.
    """

    def __init__(self, *answers: dict[str, object], rate_limited: frozenset[str] = frozenset()) -> None:
        self.requests: list[dict[str, object]] = []
        self._answers = answers or (_says(_VALID_REPLY),)
        self._rate_limited = rate_limited

    async def acompletion(self, *, messages: Messages, **params: object) -> dict[str, object]:
        self.requests.append({"messages": list(messages), **params})
        if str(params.get("api_key")) in self._rate_limited:
            raise _RateLimitError("Rate limit exceeded")
        answer = self._answers[min(len(self.requests), len(self._answers)) - 1]
        return {
            "id": "chatcmpl-1",
            "model": params.get("model", ""),
            "choices": [{"index": 0, "finish_reason": "stop", "message": answer}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }


def _transport_model(provider: _ProviderDouble, model: str, *, key: str = "k0") -> TransportChatModel:
    return TransportChatModel(model=model, api_key=key, client=provider, temperature=0)


def _key_pool(provider: _ProviderDouble, model: str) -> KeyPoolLLM:
    keys = ("k1", "k2")
    pool = CredentialPool(list(keys), strategy=CredentialPoolStrategy.ROUND_ROBIN)
    return KeyPoolLLM(instances={key: _transport_model(provider, model, key=key) for key in keys}, pool=pool)


def _privacy_routing(provider: _ProviderDouble, model: str) -> PrivacyRoutingModel:
    return PrivacyRoutingModel(cloud_llm=_transport_model(provider, model))


def _fallback(provider: _ProviderDouble, model: str) -> ManagedLLM:
    return ManagedLLM(
        main_llm=_transport_model(provider, model),
        fallback_llm=_transport_model(_ProviderDouble(), model, key="kb"),
    )


_MODEL_BUILDERS: dict[str, Callable[[_ProviderDouble, str], BaseChatModel]] = {
    "single-key": _transport_model,
    "key-pool": _key_pool,
    "privacy-routing": _privacy_routing,
    "fallback": _fallback,
}
_MODEL_NAMES = {"takes-response-format": _TAKES_RESPONSE_FORMAT, "rejects-response-format": _REJECTS_RESPONSE_FORMAT}
_EVERY_CHAT_MODEL = pytest.mark.parametrize("build", _MODEL_BUILDERS.values(), ids=_MODEL_BUILDERS.keys())
_EVERY_MODEL_NAME = pytest.mark.parametrize("model", _MODEL_NAMES.values(), ids=_MODEL_NAMES.keys())


def _without_key(request: dict[str, object]) -> dict[str, object]:
    return {name: value for name, value in request.items() if name != "api_key"}


def _sent_messages(request: dict[str, object]) -> list[object]:
    messages = request["messages"]
    assert isinstance(messages, list)
    return messages


def _assert_json_mode_as_the_model_allows(request: dict[str, object], model: str) -> None:
    if model == _REJECTS_RESPONSE_FORMAT:
        assert "response_format" not in request
    else:
        assert request["response_format"] == {"type": "json_object"}
    assert request["stream"] is False
    assert not request.get("tools")
    assert not request.get("tool_choice")


@_EVERY_CHAT_MODEL
@_EVERY_MODEL_NAME
async def test_every_chat_model_asks_in_json_mode_with_the_contract_and_without_a_tool(
    build: Callable[[_ProviderDouble, str], BaseChatModel], model: str
) -> None:
    provider = _ProviderDouble()

    verdict = await build(provider, model).with_structured_output(Verdict).ainvoke(_MESSAGES)

    assert verdict == Verdict(decision="allow", reason="ok")
    (request,) = provider.requests
    _assert_json_mode_as_the_model_allows(request, model)
    assert _sent_messages(request)[0] == {"role": "system", "content": "rules"}
    assert _sent_messages(request)[-1] == {"role": "user", "content": f"question\n\n{_CONTRACT}"}


@_EVERY_MODEL_NAME
async def test_the_wrappers_send_exactly_what_a_single_key_sends(model: str) -> None:
    sent: dict[str, dict[str, object]] = {}
    for name, build in _MODEL_BUILDERS.items():
        provider = _ProviderDouble()
        await build(provider, model).with_structured_output(Verdict).ainvoke(_MESSAGES)
        sent[name] = _without_key(provider.requests[0])

    assert sent["key-pool"] == sent["single-key"]
    assert sent["privacy-routing"] == sent["single-key"]
    assert sent["fallback"] == sent["single-key"]


@_EVERY_CHAT_MODEL
@pytest.mark.parametrize("reply", ["allow", "Sure: deny", json.dumps({"decision": "maybe", "reason": "x"})])
async def test_a_reply_outside_the_contract_raises_on_every_chat_model(
    build: Callable[[_ProviderDouble, str], BaseChatModel], reply: str
) -> None:
    provider = _ProviderDouble(_says(reply))

    with pytest.raises(OutputParserException):
        await build(provider, _TAKES_RESPONSE_FORMAT).with_structured_output(Verdict).ainvoke(_MESSAGES)


@_EVERY_CHAT_MODEL
@_EVERY_MODEL_NAME
async def test_an_empty_answer_is_asked_again_in_the_same_way_on_every_chat_model(
    build: Callable[[_ProviderDouble, str], BaseChatModel], model: str
) -> None:
    provider = _ProviderDouble(_says(""), _says(_VALID_REPLY))

    verdict = await build(provider, model).with_structured_output(Verdict).ainvoke(_MESSAGES)

    assert verdict == Verdict(decision="allow", reason="ok")
    first, second = provider.requests
    assert _without_key(second) == _without_key(first)


@_EVERY_CHAT_MODEL
@_EVERY_MODEL_NAME
async def test_an_answer_found_only_in_the_reasoning_is_taken_without_asking_again_on_every_chat_model(
    build: Callable[[_ProviderDouble, str], BaseChatModel], model: str
) -> None:
    provider = _ProviderDouble(_says("", reasoning=_VALID_REPLY))

    verdict = await build(provider, model).with_structured_output(Verdict).ainvoke(_MESSAGES)

    assert verdict == Verdict(decision="allow", reason="ok")
    assert len(provider.requests) == 1


@_EVERY_CHAT_MODEL
@_EVERY_MODEL_NAME
async def test_a_schema_nothing_validates_is_asked_in_json_mode_without_a_contract_on_every_chat_model(
    build: Callable[[_ProviderDouble, str], BaseChatModel], model: str
) -> None:
    provider = _ProviderDouble(_says(json.dumps({"text": "t"})))

    note = await build(provider, model).with_structured_output(Note).ainvoke(_MESSAGES)

    assert note == {"text": "t"}
    (request,) = provider.requests
    _assert_json_mode_as_the_model_allows(request, model)
    assert _sent_messages(request)[-1] == {"role": "user", "content": "question"}


async def test_a_pooled_structured_call_keeps_json_mode_when_the_pool_rotates_to_another_key() -> None:
    provider = _ProviderDouble(rate_limited=frozenset({"k1"}))

    verdict = await _key_pool(provider, _TAKES_RESPONSE_FORMAT).with_structured_output(Verdict).ainvoke(_MESSAGES)

    assert verdict.decision == "allow"
    assert provider.requests[0]["api_key"] == "k1"
    assert provider.requests[-1]["api_key"] == "k2"
    assert all(request["response_format"] == {"type": "json_object"} for request in provider.requests)
    assert all(not request.get("tools") for request in provider.requests)


@pytest.mark.parametrize(
    ("level", "answering", "silent"),
    [(SensitivityLevel.S1, "cloud", "local"), (SensitivityLevel.S3, "local", "cloud")],
    ids=["safe-turn-goes-to-cloud", "confidential-turn-stays-local"],
)
async def test_a_structured_call_is_routed_by_the_sensitivity_of_the_turn(
    level: SensitivityLevel, answering: str, silent: str
) -> None:
    providers = {"cloud": _ProviderDouble(), "local": _ProviderDouble()}
    router = PrivacyRoutingModel(
        cloud_llm=_transport_model(providers["cloud"], _TAKES_RESPONSE_FORMAT, key="kc"),
        local_llm=_transport_model(providers["local"], _TAKES_RESPONSE_FORMAT, key="kl"),
        routing_config=PrivacyRoutingConfig(local_model="ollama/test", s3_strategy="local"),
    )
    tracker = MagicMock(current_turn_level=level)

    with patch(_TRACKER_PATCH, return_value=tracker):
        await router.with_structured_output(Verdict).ainvoke(_MESSAGES)

    assert len(providers[answering].requests) == 1
    assert providers[answering].requests[0]["response_format"] == {"type": "json_object"}
    assert providers[silent].requests == []


async def test_fallback_hands_the_binding_to_its_main_model() -> None:
    main = MagicMock(spec=BaseChatModel)
    managed = ManagedLLM(main_llm=main, fallback_llm=MagicMock(spec=BaseChatModel))

    runnable = managed.with_structured_output(Verdict, include_raw=True)

    main.with_structured_output.assert_called_once_with(Verdict, include_raw=True)
    assert runnable is main.with_structured_output.return_value
