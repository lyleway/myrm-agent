"""Model catalog: lookup rules, runtime registrations, cache-aware pricing and the bundled snapshot."""

from __future__ import annotations

from datetime import date

import pytest

from myrm_agent_harness.toolkits.llms.catalog import (
    BUILTIN_CLOUD_PROVIDERS,
    cost_per_token,
    infer_builtin_cloud_facts,
    is_builtin_cloud_provider,
    is_deprecated,
    known_models,
    model_facts,
    model_info,
    resolve_catalog_window,
    store,
    strip_openrouter_routing_variant,
    supports_web_search,
)


def _overlay_model(model: str, info: dict[str, object]) -> None:
    store.replace_catalog_snapshot(
        store.overlay_snapshot_entries(store._snapshot(), {model: info}),
        source="test",
    )

class TestLookup:
    def test_an_exact_key_wins(self) -> None:
        _overlay_model("vendor-a/model-x", {"provider": "vendor-a", "max_input_tokens": 1})
        _overlay_model("model-x", {"provider": "vendor-b", "max_input_tokens": 2})
        assert (model_info("vendor-a/model-x") or {})["max_input_tokens"] == 1
        assert (model_info("model-x") or {})["max_input_tokens"] == 2

    def test_a_qualified_id_finds_the_providers_own_qualified_entry(self) -> None:
        _overlay_model("vendor-a/model-q", {"provider": "vendor-a", "max_input_tokens": 10})
        assert (model_info("VENDOR-A/model-q") or {})["max_input_tokens"] == 10

    def test_a_qualified_id_finds_a_bare_entry_only_when_the_same_provider_owns_it(self) -> None:
        _overlay_model("model-y", {"provider": "vendor-a", "max_input_tokens": 5})
        assert model_info("vendor-a/model-y") is not None
        assert model_info("vendor-b/model-y") is None

    def test_a_bare_id_without_a_hint_resolves_to_the_bare_entry(self) -> None:
        _overlay_model("model-z", {"provider": "vendor-a"})
        assert model_info("model-z") is not None

    def test_a_provider_hint_finds_the_qualified_entry_of_a_bare_id(self) -> None:
        _overlay_model("vendor-a/model-h", {"provider": "vendor-a", "max_input_tokens": 7})
        assert (model_info("model-h", "vendor-a") or {})["max_input_tokens"] == 7
        assert model_info("model-h", "vendor-b") is None

    def test_an_unknown_or_empty_id_has_no_entry(self) -> None:
        assert model_info("") is None
        assert model_info("no-such-model-anywhere") is None
        assert model_info("vendor-a/no-such-model-anywhere") is None

    def test_a_spelling_that_differs_only_by_case_finds_the_entry_and_an_exact_spelling_wins(self) -> None:
        _overlay_model("Vendor-C/Model-Mixed", {"provider": "vendor-c", "max_input_tokens": 3})
        assert (model_info("vendor-c/model-mixed") or {})["max_input_tokens"] == 3
        assert (model_info("VENDOR-C/MODEL-MIXED") or {})["max_input_tokens"] == 3
        _overlay_model("vendor-c/model-mixed", {"provider": "vendor-c", "max_input_tokens": 4})
        assert (model_info("vendor-c/model-mixed") or {})["max_input_tokens"] == 4
        assert (model_info("Vendor-C/Model-Mixed") or {})["max_input_tokens"] == 3

    def test_a_mixed_case_snapshot_key_resolves_from_any_spelling(self) -> None:
        key = next(name for name in known_models() if name != name.lower())
        assert model_info(key.lower()) is not None
        assert model_info(key.upper()) is not None


class TestFacts:
    """``model_facts`` widens the lookup for facts of the model itself; ``model_info`` stays provider-strict."""

    def test_a_gateway_route_resolves_to_the_model_behind_it(self) -> None:
        _overlay_model("model-g", {"provider": "vendor-a", "max_input_tokens": 9})
        assert model_info("gateway/model-g") is None
        assert (model_facts("gateway/model-g") or {})["max_input_tokens"] == 9
        assert (model_facts("gateway/vendor-b/model-g") or {})["max_input_tokens"] == 9

    def test_each_leading_segment_is_dropped_in_turn_before_giving_up(self) -> None:
        _overlay_model("vendor-a/model-d", {"provider": "vendor-a", "max_input_tokens": 5})
        assert (model_facts("hub/vendor-a/model-d") or {})["max_input_tokens"] == 5

    def test_a_strict_hit_beats_the_stripped_route(self) -> None:
        _overlay_model("gateway/model-g", {"provider": "gateway", "max_input_tokens": 1})
        _overlay_model("model-g", {"provider": "vendor-a", "max_input_tokens": 9})
        assert (model_facts("gateway/model-g") or {})["max_input_tokens"] == 1

    def test_an_unknown_or_empty_id_has_no_facts(self) -> None:
        assert model_facts("") is None
        assert model_facts("gateway/no-such-model-anywhere") is None


class TestRegistration:
    def test_a_registration_beats_the_snapshot_and_is_listed(self) -> None:
        _overlay_model("gpt-4o", {"provider": "openai", "input_cost_per_token": 1.0})
        assert (model_info("gpt-4o") or {})["input_cost_per_token"] == 1.0
        assert known_models()["gpt-4o"]["input_cost_per_token"] == 1.0

    def test_a_registration_keeps_the_limits_and_flags_it_does_not_state(self) -> None:
        _overlay_model("gpt-4o", {"provider": "openai", "input_cost_per_token": 1.0, "output_cost_per_token": 2.0})
        info = model_info("gpt-4o") or {}
        assert info["input_cost_per_token"] == 1.0
        assert isinstance(info["max_input_tokens"], int) and info["max_input_tokens"] > 0
        assert info["supports_vision"] is True

    def test_a_registration_under_a_route_id_inherits_the_entry_its_provider_owns(self) -> None:
        _overlay_model(
            "openai/gpt-4o", {"provider": "openai", "input_cost_per_token": 1.0, "output_cost_per_token": 2.0}
        )
        routed = model_info("openai/gpt-4o") or {}
        assert routed["input_cost_per_token"] == 1.0
        assert isinstance(routed["max_input_tokens"], int) and routed["max_input_tokens"] > 0
        assert (model_info("gpt-4o") or {})["input_cost_per_token"] != 1.0

    def test_stated_prices_replace_the_catalogs_whole_price_group(self) -> None:
        assert "cache_read_input_token_cost" in (model_info("claude-sonnet-4-5") or {})
        _overlay_model(
            "claude-sonnet-4-5",
            {"provider": "anthropic", "input_cost_per_token": 1.0, "output_cost_per_token": 2.0},
        )
        stated = {field for field in (model_info("claude-sonnet-4-5") or {}) if "_cost" in field}
        assert stated == {"input_cost_per_token", "output_cost_per_token"}

    def test_registering_again_starts_from_the_snapshot_and_never_accumulates(self) -> None:
        priced: dict[str, object] = {"provider": "vendor-a", "input_cost_per_token": 1.0, "output_cost_per_token": 1.0}
        base = store._load_bundled_entries()
        store.replace_catalog_snapshot(
            store.overlay_snapshot_entries(base, {"vendor-a/again": {**priced, "max_input_tokens": 5}}),
            source="test",
        )
        store.replace_catalog_snapshot(
            store.overlay_snapshot_entries(base, {"vendor-a/again": priced}),
            source="test",
        )
        assert "max_input_tokens" not in (model_info("vendor-a/again") or {})

    def test_the_stored_entry_is_a_copy(self) -> None:
        info: dict[str, object] = {"provider": "vendor-a", "max_tokens": 3}
        _overlay_model("vendor-a/copy", info)
        info["max_tokens"] = 99
        assert (model_info("vendor-a/copy") or {})["max_tokens"] == 3


class TestDeprecation:
    def test_an_entry_is_deprecated_from_the_day_its_date_comes(self) -> None:
        today = date(2026, 1, 1)
        assert is_deprecated({"deprecation_date": "2026-01-01"}, today=today)
        assert is_deprecated({"deprecation_date": "2025-12-31"}, today=today)
        assert not is_deprecated({"deprecation_date": "2026-01-02"}, today=today)

    def test_an_absent_or_malformed_date_never_deprecates(self) -> None:
        assert not is_deprecated({})
        assert not is_deprecated({"deprecation_date": "soon"})
        assert not is_deprecated({"deprecation_date": 20260101})


class TestSnapshot:
    def test_it_is_bundled_and_never_shrinks_below_what_earlier_syncs_collected(self) -> None:
        assert len(known_models()) >= 4450

    @pytest.mark.parametrize(
        "model",
        ["claude-opus-4-1", "claude-3-haiku-20240307", "command-r-plus", "chatgpt-4o-latest", "gpt-4-turbo-preview"],
    )
    def test_models_upstream_no_longer_lists_but_providers_still_serve_keep_their_facts(self, model: str) -> None:
        info = model_info(model)
        assert info is not None
        assert isinstance(info["input_cost_per_token"], float) and info["input_cost_per_token"] > 0
        assert isinstance(info["max_input_tokens"], int) and info["max_input_tokens"] > 0

    @pytest.mark.parametrize("model", ["gpt-4o", "claude-sonnet-4-5", "deepseek-chat", "gemini-2.5-pro"])
    def test_flagship_models_carry_prices_and_a_window(self, model: str) -> None:
        info = model_info(model)
        assert info is not None
        assert isinstance(info["input_cost_per_token"], float) and info["input_cost_per_token"] > 0
        assert isinstance(info["output_cost_per_token"], float) and info["output_cost_per_token"] > 0
        assert isinstance(info["max_input_tokens"], int) and info["max_input_tokens"] > 0

    def test_every_entry_names_its_owning_provider_under_the_key_the_lookup_reads(self) -> None:
        assert all(isinstance(e.get("provider"), str) for e in known_models().values())
        assert all("litellm_provider" not in e for e in known_models().values())

    def test_native_search_flag_is_read_as_a_strict_boolean(self) -> None:
        assert supports_web_search("gpt-4o-search-preview")
        assert not supports_web_search("gpt-4o")
        assert not supports_web_search("no-such-model-anywhere")


class TestCost:
    @staticmethod
    def _register(**rates: object) -> None:
        _overlay_model("vendor-a/priced", {"provider": "vendor-a", **rates})

    def test_plain_input_and_output(self) -> None:
        self._register(input_cost_per_token=2e-6, output_cost_per_token=6e-6)
        assert cost_per_token("vendor-a/priced", 1000, 500) == pytest.approx((2e-3, 3e-3))

    def test_cache_reads_and_writes_are_billed_at_their_own_rates(self) -> None:
        self._register(
            input_cost_per_token=2e-6,
            output_cost_per_token=6e-6,
            cache_read_input_token_cost=5e-7,
            cache_creation_input_token_cost=2.5e-6,
        )
        prompt, completion = cost_per_token(
            "vendor-a/priced", 1000, 0, cache_read_tokens=600, cache_write_tokens=100
        ) or (0, 0)
        # 300 fresh @ 2/M + 600 read @ 0.5/M + 100 written @ 2.5/M
        assert prompt == pytest.approx(300 * 2e-6 + 600 * 5e-7 + 100 * 2.5e-6)
        assert completion == 0

    def test_an_unlisted_cache_price_is_billed_at_the_input_rate_not_for_free(self) -> None:
        self._register(input_cost_per_token=2e-6, output_cost_per_token=6e-6)
        prompt, _ = cost_per_token("vendor-a/priced", 1000, 0, cache_read_tokens=1000) or (0, 0)
        assert prompt == pytest.approx(1000 * 2e-6)

    def test_cached_counts_are_clamped_to_the_prompt(self) -> None:
        self._register(input_cost_per_token=1e-6, output_cost_per_token=1e-6, cache_read_input_token_cost=1e-7)
        prompt, _ = cost_per_token("vendor-a/priced", 100, 0, cache_read_tokens=500, cache_write_tokens=500) or (0, 0)
        assert prompt == pytest.approx(100 * 1e-7)

    def test_a_long_prompt_switches_every_rate_to_the_higher_tier(self) -> None:
        self._register(
            input_cost_per_token=1e-6,
            output_cost_per_token=2e-6,
            input_cost_per_token_above_200k_tokens=2e-6,
            output_cost_per_token_above_200k_tokens=4e-6,
        )
        assert cost_per_token("vendor-a/priced", 200_000, 10) == pytest.approx((0.2, 20e-6))
        assert cost_per_token("vendor-a/priced", 200_001, 10) == pytest.approx((200_001 * 2e-6, 40e-6))

    def test_an_unpriced_or_partially_priced_model_has_no_cost(self) -> None:
        self._register(input_cost_per_token=1e-6)
        assert cost_per_token("vendor-a/priced", 10, 10) is None
        assert cost_per_token("no-such-model-anywhere", 10, 10) is None

    def test_a_gateway_route_is_never_billed_at_the_price_of_the_model_behind_it(self) -> None:
        """Facts are shared across a route; a price is the route's own, so billing stays provider-strict."""
        self._register(input_cost_per_token=1e-6, output_cost_per_token=1e-6)
        assert model_facts("gateway/vendor-a/priced") is not None
        assert cost_per_token("gateway/vendor-a/priced", 10, 10) is None
        assert cost_per_token("gateway/gpt-4o", 10, 10) is None

    def test_negative_counts_never_produce_negative_cost(self) -> None:
        self._register(input_cost_per_token=1e-6, output_cost_per_token=1e-6)
        prompt, completion = cost_per_token("vendor-a/priced", -5, -5) or (1, 1)
        assert prompt == 0 and completion == 0


class TestProviderIsolationAndInference:
    def test_model_facts_with_explicit_provider_never_strips_across_providers(self) -> None:
        assert model_facts("fake/gpt-4o", "bedrock_converse") is None
        assert model_info("fake/gpt-4o", "bedrock_converse") is None

    def test_openrouter_routing_variant_stripping_rules(self) -> None:
        for suffix in (":nitro", ":floor", ":exacto", ":online"):
            assert (
                strip_openrouter_routing_variant(f"openrouter/anthropic/claude-sonnet-4.5{suffix}")
                == "openrouter/anthropic/claude-sonnet-4.5"
            )
            resolved = resolve_catalog_window(f"openrouter/anthropic/claude-sonnet-4.5{suffix}")
            assert resolved.source == "declared"
            assert resolved.tokens is not None and resolved.tokens > 0

        # Non-routing suffixes and non-OpenRouter models must never be stripped.
        assert strip_openrouter_routing_variant("openrouter/z-ai/glm-5.3:free") == "openrouter/z-ai/glm-5.3:free"
        assert (
            strip_openrouter_routing_variant("openrouter/minimax/MiniMax-M3.1-Flash-Preview")
            == "openrouter/minimax/MiniMax-M3.1-Flash-Preview"
        )
        assert strip_openrouter_routing_variant("openai/gpt-4o:nitro") == "openai/gpt-4o:nitro"
        assert strip_openrouter_routing_variant("openai/gpt-4o-latest") == "openai/gpt-4o-latest"
        assert strip_openrouter_routing_variant("anthropic/claude-sonnet-4-5:extended") == (
            "anthropic/claude-sonnet-4-5:extended"
        )

    def test_builtin_cloud_inference_covers_gap_providers_and_refuses_local_and_custom(self) -> None:
        from myrm_agent_harness.agent.config.provider_routing import BUILTIN_PROVIDER_ROUTE_SEGMENT

        expected_cloud = set(BUILTIN_PROVIDER_ROUTE_SEGMENT.keys()) - {"ollama", "lm_studio"}
        assert expected_cloud.issubset(BUILTIN_CLOUD_PROVIDERS)
        assert not is_builtin_cloud_provider("ollama")
        assert not is_builtin_cloud_provider("lm_studio")
        assert not is_builtin_cloud_provider("my_custom_proxy")

        for route in (
            "siliconflow/deepseek-ai/DeepSeek-V3.2",
            "ai302/claude-sonnet-4-5",
            "volcengine/deepseek-v3.2",
            "nvidia/deepseek-ai/deepseek-r1",
            "xiaomi_mimo/mimo-v2-flash",
        ):
            resolved = resolve_catalog_window(route)
            assert resolved.source == "catalog_inferred", route
            assert resolved.tokens is not None and resolved.tokens >= 128_000

        minimax_declared = resolve_catalog_window("minimax/MiniMax-M2.5")
        assert minimax_declared.source == "declared"
        assert minimax_declared.tokens == 1_000_000

        # Unknown previews, OpenRouter :free without catalog entry, local & unmapped custom stay unknown.
        for unknown_route in (
            "openrouter/z-ai/glm-5.3:free",
            "minimax/MiniMax-Unlisted-Preview",
            "my_custom_proxy/gpt-4o",
            "ollama/gpt-4o",
            "lm_studio/claude-sonnet-4-5",
        ):
            resolved = resolve_catalog_window(unknown_route)
            assert resolved.tokens is None, unknown_route
            assert resolved.source == "unknown", unknown_route

    def test_explicit_entries_cover_unreported_1m_cloud_models_without_suffix_stripping(self) -> None:
        m31_flash = resolve_catalog_window("minimax/MiniMax-M3.1-Flash")
        assert m31_flash.source == "declared"
        assert m31_flash.tokens == 1_000_000
        assert cost_per_token("minimax/MiniMax-M3.1-Flash", 1_000_000, 1_000_000) == pytest.approx((0.15, 0.6))

        m31_preview = resolve_catalog_window("minimax/MiniMax-M3.1-Flash-Preview")
        assert m31_preview.source == "declared"
        assert m31_preview.tokens == 1_000_000
        # Preview entry carries verified window/capabilities only; never fabricates prices.
        assert cost_per_token("minimax/MiniMax-M3.1-Flash-Preview", 1_000, 1_000) is None

        hy4_flash = resolve_catalog_window("opencode_go/hy4-flash")
        assert hy4_flash.source == "declared"
        assert hy4_flash.tokens == 983_040
        hy4_info = model_info("opencode_go/hy4-flash")
        assert hy4_info is not None
        assert hy4_info["max_output_tokens"] == 65_536

        # Regression guard: suffix/date variants must keep their own declared windows and never strip to base models.
        for suffixed_route, expected_tokens, base_route, base_tokens in (
            ("azure/o1-preview", 128_000, "azure/o1", 200_000),
            ("gemini/gemini-3.1-flash-image-preview", 65_536, "gemini/gemini-3.1-flash-image", 131_072),
            ("mistral/mistral-medium-2312", 32_000, "mistral/mistral-medium", 262_144),
        ):
            suffixed = resolve_catalog_window(suffixed_route)
            base = resolve_catalog_window(base_route)
            assert suffixed.source == "declared" and suffixed.tokens == expected_tokens
            assert base.source == "declared" and base.tokens == base_tokens

        # Unlisted preview / dated variants must stay unknown rather than inheriting the base model's window.
        for unlisted_variant in (
            "mistral/mistral-medium-9999",
            "minimax/MiniMax-M3.1-Flash-20991231",
            "opencode_go/hy4-flash-preview",
        ):
            resolved = resolve_catalog_window(unlisted_variant)
            assert resolved.tokens is None, unlisted_variant
            assert resolved.source == "unknown", unlisted_variant

    def test_inferred_facts_use_lower_median_and_unanimous_booleans_without_prices(self) -> None:
        _overlay_model(
            "vendor-a/uni-model",
            {
                "provider": "vendor-a",
                "max_input_tokens": 32_000,
                "supports_vision": True,
                "supports_reasoning": True,
                "input_cost_per_token": 1e-6,
            },
        )
        _overlay_model(
            "vendor-b/uni-model",
            {
                "provider": "vendor-b",
                "max_input_tokens": 128_000,
                "supports_vision": True,
                "supports_reasoning": False,
                "input_cost_per_token": 2e-6,
            },
        )
        _overlay_model(
            "vendor-c/uni-model",
            {
                "provider": "vendor-c",
                "max_input_tokens": 200_000,
                "supports_vision": True,
                "supports_reasoning": True,
            },
        )
        _overlay_model(
            "vendor-d/uni-model",
            {
                "provider": "vendor-d",
                "max_input_tokens": 1_000_000,
                "supports_vision": True,
            },
        )
        inferred = infer_builtin_cloud_facts("siliconflow/uni-model", "siliconflow")
        assert inferred is not None
        # Sorted [32_000, 128_000, 200_000, 1_000_000] -> lower_median is index 1 = 128_000
        assert inferred.max_input_tokens == 128_000
        # Unanimous True -> True; conflicting True/False -> None
        assert inferred.supports_vision is True
        assert inferred.supports_reasoning is None
        assert not hasattr(inferred, "input_cost_per_token")
        assert not hasattr(inferred, "supports_prompt_caching")
        assert not hasattr(inferred, "supports_web_search")
        # Local & custom rejected outright
        assert infer_builtin_cloud_facts("ollama/uni-model", "ollama") is None
        assert infer_builtin_cloud_facts("custom-gw/uni-model", "custom-gw") is None

    def test_null_window_vendor_entry_does_not_shadow_flagship_tail_and_blocks_generic_aliases(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from myrm_agent_harness.toolkits.llms.catalog import inference as inference_mod

        # Flagship models with null-window aggregator rows (e.g. perplexity/openai/gpt-5.4) recover
        # their real large windows via tail fallback for built-in cloud gateways.
        for route, min_expected in (
            ("vercel_ai_gateway/openai/gpt-5.4", 900_000),
            ("vercel_ai_gateway/anthropic/claude-opus-4-6", 1_000_000),
            ("vercel_ai_gateway/google/gemini-3.8-flash", 1_000_000),
        ):
            resolved = resolve_catalog_window(route)
            assert resolved.source == "catalog_inferred", route
            assert resolved.tokens is not None and resolved.tokens >= min_expected, (route, resolved)

        # Generic single-segment router aliases must never match unrelated openrouter/* router entries.
        for generic_route in (
            "fireworks_ai/accounts/fireworks/routers/auto",
            "vercel_ai_gateway/auto",
            "vercel_ai_gateway/free",
            "vercel_ai_gateway/router",
        ):
            resolved = resolve_catalog_window(generic_route)
            assert resolved.source == "unknown", (generic_route, resolved)
            assert resolved.tokens is None, (generic_route, resolved)

        # Strict OpenRouter canonical qualified slug keeps its exact declared entry.
        or_auto = resolve_catalog_window("openrouter/openrouter/auto", "openrouter")
        assert or_auto.source == "declared"
        assert or_auto.tokens == 2_000_000

        # Explicit boolean conflict on the specific vendor/model bucket must stop fallback (never leak to tail),
        # while a missing window on the specific bucket still falls back to the tail bucket.
        fake_index = {
            "acme/flagship-x": (
                {"provider": "proxy-a", "supports_reasoning": True},
                {"provider": "proxy-b", "supports_reasoning": False},
            ),
            "flagship-x": (
                {"provider": "acme", "max_input_tokens": 500_000, "supports_vision": True, "supports_reasoning": True},
            ),
        }
        monkeypatch.setattr(inference_mod, "_active_candidate_index", lambda _generation: fake_index)
        facts = infer_builtin_cloud_facts("vercel_ai_gateway/acme/flagship-x", "vercel_ai_gateway")
        assert facts is not None
        assert facts.max_input_tokens == 500_000
        assert facts.supports_vision is True
        assert facts.supports_reasoning is None
