"""A structured answer is asked for the same way whichever chat model the caller holds.

A single key, a key pool, privacy routing and the fallback wrapper all put the model in JSON mode, end the last human
message with the reply contract and parse strictly, so a caller gets the same request and the same shape of answer
however many keys or routes the user has. The real model stack runs here against a transport double and the tests
compare what reaches the provider.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal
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

_MODEL = "gpt-4o"
_TRACKER_PATCH = "myrm_agent_harness.core.security.guards.privacy_tracker.get_privacy_tracker"
_VALID_REPLY = json.dumps({"decision": "allow", "reason": "ok"})


class Verdict(BaseModel):
    decision: Literal["allow", "deny"] = Field(description="The decision")
    reason: str = Field(description="Why")


_CONTRACT = PydanticOutputParser(pydantic_object=Verdict).get_format_instructions()
_MESSAGES = [SystemMessage(content="rules"), HumanMessage(content="question")]


class _ProviderDouble(LLMTransport):
    """Records every provider request, answers ``reply``; keys in ``rate_limited`` answer HTTP 429."""

    def __init__(self, reply: str = _VALID_REPLY, rate_limited: frozenset[str] = frozenset()) -> None:
        self.requests: list[dict[str, Any]] = []
        self._reply = reply
        self._rate_limited = rate_limited

    async def acompletion(self, **params: Any) -> Any:
        self.requests.append(params)
        if str(params.get("api_key")) in self._rate_limited:
            error = Exception("Rate limit exceeded")
            error.status_code = 429  # type: ignore[attr-defined]
            raise error
        return {
            "id": "chatcmpl-1",
            "model": _MODEL,
            "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": self._reply}}
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }


def _transport_model(provider: _ProviderDouble, key: str = "k0") -> TransportChatModel:
    return TransportChatModel(model=_MODEL, api_key=key, client=provider, temperature=0)


def _key_pool(provider: _ProviderDouble) -> KeyPoolLLM:
    keys = ("k1", "k2")
    pool = CredentialPool(list(keys), strategy=CredentialPoolStrategy.ROUND_ROBIN)
    return KeyPoolLLM(instances={key: _transport_model(provider, key) for key in keys}, pool=pool)


def _privacy_routing(provider: _ProviderDouble) -> PrivacyRoutingModel:
    return PrivacyRoutingModel(cloud_llm=_transport_model(provider))


def _fallback(provider: _ProviderDouble) -> ManagedLLM:
    return ManagedLLM(main_llm=_transport_model(provider), fallback_llm=_transport_model(_ProviderDouble(), "kb"))


_MODEL_BUILDERS: dict[str, Callable[[_ProviderDouble], BaseChatModel]] = {
    "single-key": _transport_model,
    "key-pool": _key_pool,
    "privacy-routing": _privacy_routing,
    "fallback": _fallback,
}
_EVERY_MODEL = pytest.mark.parametrize("build", _MODEL_BUILDERS.values(), ids=_MODEL_BUILDERS.keys())


def _without_key(request: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in request.items() if name != "api_key"}


@_EVERY_MODEL
async def test_every_chat_model_asks_in_json_mode_with_the_contract_and_without_a_tool(
    build: Callable[[_ProviderDouble], BaseChatModel],
) -> None:
    provider = _ProviderDouble()

    verdict = await build(provider).with_structured_output(Verdict).ainvoke(_MESSAGES)

    assert verdict == Verdict(decision="allow", reason="ok")
    (request,) = provider.requests
    assert request["response_format"] == {"type": "json_object"}
    assert request["stream"] is False
    assert not request.get("tools")
    assert not request.get("tool_choice")
    assert request["messages"][0] == {"role": "system", "content": "rules"}
    assert request["messages"][-1] == {"role": "user", "content": f"question\n\n{_CONTRACT}"}


async def test_the_wrappers_send_exactly_what_a_single_key_sends() -> None:
    sent: dict[str, dict[str, Any]] = {}
    for name, build in _MODEL_BUILDERS.items():
        provider = _ProviderDouble()
        await build(provider).with_structured_output(Verdict).ainvoke(_MESSAGES)
        sent[name] = _without_key(provider.requests[0])

    assert sent["key-pool"] == sent["single-key"]
    assert sent["privacy-routing"] == sent["single-key"]
    assert sent["fallback"] == sent["single-key"]


@_EVERY_MODEL
@pytest.mark.parametrize("reply", ["allow", "Sure: deny", json.dumps({"decision": "maybe", "reason": "x"})])
async def test_a_reply_outside_the_contract_raises_on_every_chat_model(
    build: Callable[[_ProviderDouble], BaseChatModel], reply: str
) -> None:
    provider = _ProviderDouble(reply=reply)

    with pytest.raises(OutputParserException):
        await build(provider).with_structured_output(Verdict).ainvoke(_MESSAGES)


async def test_a_pooled_structured_call_keeps_json_mode_when_the_pool_rotates_to_another_key() -> None:
    provider = _ProviderDouble(rate_limited=frozenset({"k1"}))

    verdict = await _key_pool(provider).with_structured_output(Verdict).ainvoke(_MESSAGES)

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
        cloud_llm=_transport_model(providers["cloud"], "kc"),
        local_llm=_transport_model(providers["local"], "kl"),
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
