"""Full-snapshot namespace isolation and zero-regression invariants for catalog._resolve (R7)."""

from __future__ import annotations

from datetime import date

from myrm_agent_harness.agent.config.provider_routing import (
    canonical_catalog_provider_family,
    catalog_provider_matches_owner,
)
from myrm_agent_harness.toolkits.llms.catalog import cost_per_token, is_deprecated, model_facts, model_info
from myrm_agent_harness.toolkits.llms.catalog.store import _snapshot


def test_gemini_bare_with_provider_matches_qualified_and_never_hijacked_by_vertex() -> None:
    by_hint = model_info("gemini-2.5-pro", "gemini")
    by_prefix = model_info("gemini/gemini-2.5-pro")
    assert by_hint is not None
    assert by_prefix is not None
    assert by_hint == by_prefix
    assert str(by_hint.get("provider", "")).lower() == "gemini"
    assert is_deprecated(by_hint, today=date(2026, 12, 29)) == is_deprecated(by_prefix, today=date(2026, 12, 29))

    # An unrelated provider asking for bare `gemini-2.5-pro` must never receive Vertex AI's bare entry.
    assert model_info("gemini-2.5-pro", "openrouter") is None
    assert model_facts("gemini-2.5-pro", "openrouter") is None


def test_sub_provider_family_bare_entries_never_regress_to_none() -> None:
    # Vertex AI, Bedrock/Converse, Cohere/Cohere-Chat, and text-completion-openai bare entries must still resolve.
    assert model_info("gemini-2.5-pro", "vertex_ai") is not None
    assert model_info("gemini-2.5-flash", "vertex_ai") is not None
    assert model_info("anthropic.claude-3-5-sonnet-20241022-v2:0", "bedrock_converse") is not None
    assert model_info("command-r-plus", "cohere") is not None
    assert model_info("davinci-002", "openai") is not None


def test_full_snapshot_4475_namespace_isolation_and_zero_subfamily_loss() -> None:
    snap = _snapshot()
    assert len(snap) >= 4000

    bare_by_lower: dict[str, tuple[str, str]] = {}
    for key, val in snap.items():
        if "/" not in key:
            bare_by_lower[key.lower()] = (key, str(val.get("provider", "")).lower())

    # 1. Every bare entry must resolve when queried with its canonical family owner (0 regressions across 273+ sub-family keys).
    lost_subfamily: list[tuple[str, str]] = []
    for key, raw_provider in bare_by_lower.values():
        family = canonical_catalog_provider_family(raw_provider)
        if not family:
            continue
        hit = model_info(key, family)
        if hit is None or not catalog_provider_matches_owner(str(hit.get("provider", "")), family):
            lost_subfamily.append((key, family))
    assert lost_subfamily == [], f"Sub-family bare entries regressed: {lost_subfamily[:10]}"

    # 2. Every cross-provider `owner/bare` entry whose bare key belongs to a DIFFERENT family must resolve to `owner/bare`,
    # never getting hijacked by the unrelated bare key.
    hijacked: list[tuple[str, str, str]] = []
    checked_pairs = 0
    for key in snap:
        if "/" not in key:
            continue
        owner, bare = key.split("/", 1)
        if "/" in bare:
            continue
        bare_rec = bare_by_lower.get(bare.lower())
        if bare_rec is None:
            continue
        _, bare_provider = bare_rec
        if catalog_provider_matches_owner(bare_provider, owner):
            continue
        checked_pairs += 1
        via_hint = model_info(bare, owner)
        via_qualified = model_info(key)
        if via_hint != via_qualified:
            hijacked.append((key, str((via_hint or {}).get("provider")), str((via_qualified or {}).get("provider"))))

    assert checked_pairs >= 200
    assert hijacked == [], f"Cross-provider bare-key hijack detected: {hijacked[:10]}"


def test_cost_per_token_isolated_across_same_name_providers() -> None:
    azure_cost = cost_per_token("gpt-4o", 1_000_000, 1_000_000, provider="azure")
    azure_qualified_cost = cost_per_token("azure/gpt-4o", 1_000_000, 1_000_000)
    assert azure_cost == azure_qualified_cost
