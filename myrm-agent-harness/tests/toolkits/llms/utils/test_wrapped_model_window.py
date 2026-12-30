"""The context window of a chat model that serves requests through other chat models.

A wrapper carries no model name of its own, so the window it reports is the one of the models behind it.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.llms.adapters.chat_model.model import TransportChatModel
from myrm_agent_harness.toolkits.llms.catalog import store
from myrm_agent_harness.toolkits.llms.core.credential_pool import CredentialPool
from myrm_agent_harness.toolkits.llms.core.key_pool_llm import KeyPoolLLM
from myrm_agent_harness.toolkits.llms.fallback import ManagedLLM
from myrm_agent_harness.toolkits.llms.fallback.managed_llm import FallbackModel
from myrm_agent_harness.toolkits.llms.routing import PrivacyRoutingModel
from myrm_agent_harness.toolkits.llms.utils.model_utils import WrapsChatModels, get_model_context_limit

_LARGE = 128_000
_SMALL = 16_000



def _overlay_model(model: str, info: dict[str, object]) -> None:
    store.replace_catalog_snapshot(
        store.overlay_snapshot_entries(store._snapshot(), {model: info}),
        source="test",
    )

@pytest.fixture(autouse=True)
def _models(monkeypatch: pytest.MonkeyPatch) -> None:
    store.reset_catalog_snapshot()
    _overlay_model("vendor/large", {"max_input_tokens": _LARGE})
    _overlay_model("vendor/small", {"max_input_tokens": _SMALL})


def _chat(model: str, **kwargs: object) -> TransportChatModel:
    return TransportChatModel(model=model, wire_protocol="chat_completions", **kwargs)


class TestPrivacyRoutingModel:
    def test_the_window_is_the_smaller_of_the_cloud_and_the_local_model(self) -> None:
        routed = PrivacyRoutingModel(cloud_llm=_chat("vendor/large"), local_llm=_chat("vendor/small"))
        assert get_model_context_limit(routed) == _SMALL

        routed = PrivacyRoutingModel(cloud_llm=_chat("vendor/small"), local_llm=_chat("vendor/large"))
        assert get_model_context_limit(routed) == _SMALL

    def test_without_a_local_model_the_window_is_the_cloud_models(self) -> None:
        assert get_model_context_limit(PrivacyRoutingModel(cloud_llm=_chat("vendor/large"))) == _LARGE

    def test_a_model_that_states_no_window_does_not_decide_it(self) -> None:
        assert (
            get_model_context_limit(
                PrivacyRoutingModel(cloud_llm=_chat("vendor/unlisted"), local_llm=_chat("vendor/small"))
            )
            == _SMALL
        )
        assert (
            get_model_context_limit(
                PrivacyRoutingModel(cloud_llm=_chat("vendor/large"), local_llm=_chat("vendor/unlisted"))
            )
            == _LARGE
        )

    def test_no_window_when_neither_model_states_one(self) -> None:
        routed = PrivacyRoutingModel(cloud_llm=_chat("vendor/unlisted"), local_llm=_chat("vendor/also-unlisted"))
        assert get_model_context_limit(routed) is None

    def test_a_local_model_window_set_by_num_ctx_counts(self) -> None:
        local = _chat("vendor/unlisted-local", extra_body={"options": {"num_ctx": 8_192}})
        assert get_model_context_limit(PrivacyRoutingModel(cloud_llm=_chat("vendor/large"), local_llm=local)) == 8_192


class TestManagedLLM:
    def test_the_window_is_the_main_models_whatever_the_fallbacks_have(self) -> None:
        fallbacks = [FallbackModel(llm=_chat("vendor/small"), name="small")]
        assert get_model_context_limit(ManagedLLM(main_llm=_chat("vendor/large"), fallback_models=fallbacks)) == _LARGE

        fallbacks = [FallbackModel(llm=_chat("vendor/large"), name="large")]
        assert get_model_context_limit(ManagedLLM(main_llm=_chat("vendor/small"), fallback_models=fallbacks)) == _SMALL

    def test_the_num_ctx_of_a_local_main_model_counts(self) -> None:
        """The wrapper's name passthrough sees only the model name, which the catalog may map to a larger window."""
        local = _chat("vendor/large", extra_body={"options": {"num_ctx": 64_000}})
        assert get_model_context_limit(ManagedLLM(main_llm=local)) == 64_000


class TestKeyPoolLLM:
    def test_the_window_is_the_one_of_the_pooled_model(self) -> None:
        pool = CredentialPool(["k1", "k2"])
        pooled = KeyPoolLLM(instances={"k1": _chat("vendor/small"), "k2": _chat("vendor/small")}, pool=pool)
        assert get_model_context_limit(pooled) == _SMALL


class TestNestedWrappers:
    def test_a_managed_model_over_a_privacy_router_reports_the_smaller_window(self) -> None:
        routed = PrivacyRoutingModel(cloud_llm=_chat("vendor/large"), local_llm=_chat("vendor/small"))
        assert get_model_context_limit(ManagedLLM(main_llm=routed)) == _SMALL

    def test_a_wrapper_cannot_be_built_without_saying_which_models_it_wraps(self) -> None:
        class Silent(WrapsChatModels):
            pass

        with pytest.raises(TypeError, match="wrapped_models"):
            Silent()  # type: ignore[abstract]

    def test_bound_identity_and_window_resolve_accurately_behind_rewritten_wire_name(self) -> None:
        from myrm_agent_harness.core.config.model_identity import ModelIdentity, ResolvedModelMetadata

        _overlay_model(
            "vercel_ai_gateway/anthropic/claude-opus-4.6",
            {"provider": "vercel_ai_gateway", "max_input_tokens": 200_000},
        )
        _overlay_model(
            "anthropic/claude-opus-4.6",
            {"provider": "anthropic", "max_input_tokens": 1_000_000},
        )

        vercel_leaf = _chat(
            "openai/anthropic/claude-opus-4.6",
            resolved_metadata=ResolvedModelMetadata(
                identity=ModelIdentity.from_provider_model("vercel_ai_gateway", "anthropic/claude-opus-4.6")
            ),
        )
        assert get_model_context_limit(vercel_leaf) == 200_000

        explicit_leaf = _chat(
            "openai/unlisted-custom",
            resolved_metadata=ResolvedModelMetadata(
                identity=ModelIdentity.from_provider_model("custom_proxy", "unlisted-custom"),
                max_context_tokens=64_000,
                window_source="declared",
            ),
        )
        pool = CredentialPool(["k1", "k2"])
        pooled = KeyPoolLLM(instances={"k1": explicit_leaf, "k2": explicit_leaf}, pool=pool)
        assert get_model_context_limit(pooled) == 64_000
        assert get_model_context_limit(PrivacyRoutingModel(cloud_llm=vercel_leaf, local_llm=pooled)) == 64_000
