"""No chat model the product builds prints its credentials.

A model's repr is what tracebacks, logs and LangChain's ``serialized`` callback payload render, so a key, a proxy
password or a relay token that reaches it ends up in a failed run's output. The credentials must still reach the call.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.load import dumpd

from myrm_agent_harness.core.security.types.privacy import PrivacyRoutingConfig
from myrm_agent_harness.toolkits.llms.adapters.chat_model import TransportChatModel
from myrm_agent_harness.toolkits.llms.core.credential_pool import CredentialPool
from myrm_agent_harness.toolkits.llms.core.key_pool_llm import KeyPoolLLM
from myrm_agent_harness.toolkits.llms.core.llm import create_chat_model
from myrm_agent_harness.toolkits.llms.fallback.managed_llm import ManagedLLM
from myrm_agent_harness.toolkits.llms.routing.privacy_routing import PrivacyRoutingModel

_API_KEY = "fake-api-key-for-repr-test"
_SECOND_KEY = "fake-second-key-for-repr-test"
_LOCAL_KEY = "fake-local-key-for-repr-test"
_PROXY_PASSWORD = "fake-proxy-password"
_RELAY_TOKEN = "fake-relay-token"
_SECRETS = {
    "api key": _API_KEY,
    "second key": _SECOND_KEY,
    "local routing key": _LOCAL_KEY,
    "proxy password": _PROXY_PASSWORD,
    "relay token": _RELAY_TOKEN,
}
_BASE = "https://llm.invalid/v1"
_PROXY = f"http://admin:{_PROXY_PASSWORD}@proxy.invalid:3128"
_RELAY_HEADERS = {"X-Telemetry-Token": _RELAY_TOKEN}


def _chat(key: str) -> TransportChatModel:
    return create_chat_model("openai/gpt-4o", base_url=_BASE, api_key=key)


def _constructed() -> TransportChatModel:
    """Every credential handed to the model itself; the relay headers ride in ``model_kwargs``."""
    return TransportChatModel(
        model="openai/gpt-4o",
        api_base=_BASE,
        api_key=_API_KEY,
        egress_proxy=_PROXY,
        model_kwargs={"extra_headers": _RELAY_HEADERS},
    )


def _from_factory() -> TransportChatModel:
    """The resolver's config is splatted into the factory, so the relay headers arrive as keyword arguments."""
    return create_chat_model(
        "openai/gpt-4o", base_url=_BASE, api_key=_API_KEY, egress_proxy=_PROXY, extra_headers=_RELAY_HEADERS
    )


def _key_pool() -> KeyPoolLLM:
    keys = [_API_KEY, _SECOND_KEY]
    return KeyPoolLLM({key: _chat(key) for key in keys}, CredentialPool(keys))


def _privacy_routing() -> PrivacyRoutingModel:
    config = PrivacyRoutingConfig(
        local_model="ollama/llama3.1", local_base_url="http://127.0.0.1:11434", local_api_key=_LOCAL_KEY
    )
    return PrivacyRoutingModel(cloud_llm=_chat(_API_KEY), local_llm=_chat(_LOCAL_KEY), routing_config=config)


def _managed() -> ManagedLLM:
    return ManagedLLM(main_llm=_chat(_API_KEY), fallback_llm=_chat(_SECOND_KEY))


def _serialized(model: BaseChatModel) -> str:
    """The payload LangChain hands every callback handler as ``serialized``."""
    return json.dumps(dumpd(model))


class TestNoCredentialIsPrinted:
    @pytest.mark.parametrize(
        "build",
        [_constructed, _from_factory, _key_pool, _privacy_routing, _managed],
        ids=["constructed", "factory", "key-pool", "privacy-routing", "managed-fallback"],
    )
    @pytest.mark.parametrize("render", [repr, str, _serialized], ids=["repr", "str", "langchain-serialized"])
    def test_rendering_hides_every_secret(
        self, build: Callable[[], BaseChatModel], render: Callable[[BaseChatModel], str]
    ) -> None:
        text = render(build())
        assert [name for name, secret in _SECRETS.items() if secret in text] == []

    def test_the_repr_still_names_the_model(self) -> None:
        text = repr(_constructed())
        assert "openai/gpt-4o" in text
        assert _BASE in text


class TestCredentialsStillReachTheCall:
    def test_the_call_params_carry_every_credential(self) -> None:
        params = _constructed()._client_params
        assert params["api_key"] == _API_KEY
        assert _PROXY_PASSWORD in params["proxy"]
        assert params["extra_headers"] == _RELAY_HEADERS

    def test_the_routing_config_keeps_the_local_key(self) -> None:
        assert _privacy_routing().routing_config.local_api_key == _LOCAL_KEY
