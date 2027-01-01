"""Unit tests for R1 multi-source catalog sync, models.dev projection, and provider SSOT mapping."""

from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.agent.config.provider_routing import (
    BUILTIN_PROVIDER_MODELS_DEV_IDS,
    BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID,
    canonical_catalog_provider_family,
    catalog_provider_matches_owner,
)
from myrm_agent_harness.toolkits.llms.catalog.inference import BUILTIN_CLOUD_PROVIDERS
from myrm_agent_harness.toolkits.llms.catalog.models_dev_overlay import (
    load_bundled_models_dev_fallback,
    merge_models_dev_overlay,
    models_dev_to_catalog_entries,
    project_models_dev_catalog,
)

_spec = importlib.util.spec_from_file_location(
    "sync_model_catalog_r1",
    Path(__file__).resolve().parents[2] / "scripts/sync_model_catalog.py",
)
assert _spec is not None and _spec.loader is not None
sync_model_catalog = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = sync_model_catalog
_spec.loader.exec_module(sync_model_catalog)


def test_every_builtin_cloud_provider_covered_in_models_dev_ssot() -> None:
    assert BUILTIN_CLOUD_PROVIDERS.issubset(BUILTIN_PROVIDER_MODELS_DEV_IDS.keys())
    assert BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID["gemini"] == "google"
    assert BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID["vertex_ai"] == "google-vertex"
    assert BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID["bedrock"] == "amazon-bedrock"
    assert BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID["together_ai"] == "togetherai"
    assert BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID["fireworks_ai"] == "fireworks-ai"


def test_catalog_provider_family_equivalence_and_isolation() -> None:
    assert canonical_catalog_provider_family("vertex_ai-language-models") == "vertex_ai"
    assert canonical_catalog_provider_family("vertex_ai-anthropic_models") == "vertex_ai"
    assert canonical_catalog_provider_family("bedrock_converse") == "bedrock"
    assert canonical_catalog_provider_family("cohere_chat") == "cohere"
    assert canonical_catalog_provider_family("text-completion-openai") == "openai"

    assert catalog_provider_matches_owner("vertex_ai-language-models", "vertex_ai") is True
    assert catalog_provider_matches_owner("vertex_ai-language-models", "gemini") is False
    assert catalog_provider_matches_owner("gemini", "vertex_ai") is False
    assert catalog_provider_matches_owner("bedrock_converse", "bedrock") is True
    assert catalog_provider_matches_owner("bedrock_mantle", "bedrock") is False
    assert catalog_provider_matches_owner("anthropic", "azure_ai") is False


def test_models_dev_separates_limit_input_from_limit_context() -> None:
    raw = {
        "google": {
            "id": "google",
            "name": "Google",
            "models": {
                "gemini-split-window": {
                    "id": "gemini-split-window",
                    "name": "Gemini Split",
                    "limit": {"context": 200_000, "input": 128_000, "output": 65_536},
                    "cost": {"input": 1.25, "output": 10.0, "cache_read": 0.31},
                    "modalities": {"input": ["text", "image", "pdf"], "output": ["text"]},
                    "tool_call": True,
                    "reasoning": True,
                    "release_date": "2026-11-01",
                },
                "gemini-context-only": {
                    "id": "gemini-context-only",
                    "name": "Gemini Context Only",
                    "limit": {"context": 1_000_000, "output": 64_000},
                },
            },
        }
    }
    entries = models_dev_to_catalog_entries(raw)
    split = entries["gemini/gemini-split-window"]
    assert split["max_input_tokens"] == 128_000
    assert split["max_output_tokens"] == 65_536
    assert split["input_cost_per_token"] == pytest.approx(1.25e-6)
    assert split["output_cost_per_token"] == pytest.approx(10.0e-6)
    assert split["cache_read_input_token_cost"] == pytest.approx(0.31e-6)
    assert split["supports_vision"] is True
    assert split["supports_pdf_input"] is True
    assert split["supports_function_calling"] is True
    assert split["supports_reasoning"] is True
    assert split["release_date"] == "2026-11-01"

    ctx_only = entries["gemini/gemini-context-only"]
    assert ctx_only["max_input_tokens"] == 1_000_000


def test_merge_preserves_litellm_pricing_wire_flags_and_deprecation() -> None:
    base = {
        "anthropic/claude-tier": {
            "provider": "anthropic",
            "mode": "chat",
            "max_input_tokens": 200_000,
            "tiered_pricing": [{"range": [0, 200_000], "input_cost_per_token": 3e-6, "output_cost_per_token": 15e-6}],
            "supports_adaptive_thinking": True,
            "deprecation_date": "2027-06-01",
        }
    }
    overlay = {
        "anthropic/claude-tier": {
            "provider": "anthropic",
            "mode": "chat",
            "max_input_tokens": 1_000_000,
            "input_cost_per_token": 99e-6,
            "output_cost_per_token": 99e-6,
            "release_date": "2026-05-01",
            "status": "deprecated",
        },
        "anthropic/claude-day0": {
            "provider": "anthropic",
            "mode": "chat",
            "max_input_tokens": 200_000,
            "max_output_tokens": 64_000,
            "supports_vision": True,
        },
    }
    merged = merge_models_dev_overlay(base, overlay)
    kept = merged["anthropic/claude-tier"]
    assert kept["max_input_tokens"] == 200_000
    assert "input_cost_per_token" not in kept
    assert kept["tiered_pricing"] == base["anthropic/claude-tier"]["tiered_pricing"]
    assert kept["supports_adaptive_thinking"] is True
    assert kept["deprecation_date"] == "2027-06-01"
    assert kept["release_date"] == "2026-05-01"
    assert kept["status"] == "deprecated"

    assert merged["anthropic/claude-day0"]["max_input_tokens"] == 200_000
    assert merged["anthropic/claude-day0"]["supports_vision"] is True


def test_sync_catalog_shrink_guard_and_retirement_retention(tmp_path: Path) -> None:
    snapshot = {
        "openai/gpt-old": {"provider": "openai", "mode": "chat", "max_input_tokens": 128_000},
        "openai/gpt-keep": {"provider": "openai", "mode": "chat", "max_input_tokens": 128_000},
    }
    with pytest.raises(ValueError, match="Refusing to write"):
        sync_model_catalog.sync_catalog({}, snapshot)

    raw_litellm = {
        "openai/gpt-keep": {
            "litellm_provider": "openai",
            "mode": "chat",
            "max_input_tokens": 200_000.0,
            "input_cost_per_token": 1e-6,
            "output_cost_per_token": 2e-6,
        }
    }
    raw_models_dev = {
        "openai": {
            "id": "openai",
            "name": "OpenAI",
            "api": "https://api.openai.com/v1",
            "models": {
                "gpt-new": {
                    "id": "gpt-new",
                    "name": "GPT New",
                    "limit": {"input": 400_000, "context": 512_000, "output": 32_000},
                    "release_date": "2026-12-01",
                }
            },
        }
    }
    result, _ = sync_model_catalog.sync_catalog(raw_litellm, snapshot, raw_models_dev=raw_models_dev)
    assert "openai/gpt-old" in result.table
    assert result.table["openai/gpt-keep"]["max_input_tokens"] == 200_000
    assert result.table["openai/gpt-new"]["max_input_tokens"] == 400_000

    gz_target = tmp_path / "fallback.json.gz"
    size = sync_model_catalog.write_models_dev_fallback(raw_models_dev, gz_target)
    assert size > 0
    restored = json.loads(gzip.decompress(gz_target.read_bytes()).decode("utf-8"))
    assert restored["openai"]["api"] == "https://api.openai.com/v1"
    assert restored["openai"]["models"]["gpt-new"]["release_date"] == "2026-12-01"


def test_project_models_dev_strips_unused_fields_and_bundled_fallback_loads() -> None:
    raw = {
        "google": {
            "id": "google",
            "name": "Google",
            "api": "https://generativelanguage.googleapis.com/v1beta",
            "doc": "https://example.com/long-doc",
            "env": ["GOOGLE_API_KEY"],
            "models": {
                "gemini-x": {
                    "id": "gemini-x",
                    "name": "Gemini X",
                    "knowledge": "2026-01",
                    "open_weights": False,
                    "release_date": "2026-06-01",
                    "status": "deprecated",
                    "tool_call": True,
                    "modalities": {"input": ["text", "image"], "output": ["text"]},
                }
            },
        }
    }
    proj = project_models_dev_catalog(raw)
    google = proj["google"]
    assert "doc" not in google
    assert "env" not in google
    assert google["api"] == "https://generativelanguage.googleapis.com/v1beta"
    google_models = google.get("models")
    assert isinstance(google_models, dict)
    gemini_x = google_models["gemini-x"]
    assert isinstance(gemini_x, dict)
    assert "knowledge" not in gemini_x
    assert gemini_x["status"] == "deprecated"

    bundled = load_bundled_models_dev_fallback()
    assert bundled is not None
    parsed = json.loads(bundled.decode("utf-8"))
    assert "openai" in parsed and "google" in parsed


def test_main_local_source_is_offline_unless_models_dev_explicitly_passed(tmp_path: Path) -> None:
    litellm_path = tmp_path / "litellm.json"
    models_dev_path = tmp_path / "models_dev.json"
    out_path = tmp_path / "out.json"
    fallback_path = tmp_path / "fallback.json.gz"

    litellm_path.write_text(
        json.dumps({"openai/gpt-base": {"litellm_provider": "openai", "mode": "chat", "max_input_tokens": 64_000}}),
        encoding="utf-8",
    )
    models_dev_path.write_text(
        json.dumps(
            {
                "openai": {
                    "id": "openai",
                    "name": "OpenAI",
                    "models": {"gpt-overlay": {"id": "gpt-overlay", "name": "GPT Overlay", "limit": {"input": 256_000}}},
                }
            }
        ),
        encoding="utf-8",
    )

    assert sync_model_catalog.main(["--source", str(litellm_path), "--output", str(out_path)]) == 0
    assert list(json.loads(out_path.read_text(encoding="utf-8"))) == ["openai/gpt-base"]
    assert not fallback_path.exists()

    assert (
        sync_model_catalog.main(
            [
                "--source",
                str(litellm_path),
                "--models-dev",
                str(models_dev_path),
                "--output",
                str(out_path),
                "--fallback-output",
                str(fallback_path),
            ]
        )
        == 0
    )
    merged = json.loads(out_path.read_text(encoding="utf-8"))
    assert merged["openai/gpt-overlay"]["max_input_tokens"] == 256_000
    assert fallback_path.is_file()
