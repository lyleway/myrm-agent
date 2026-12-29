"""Unit tests for Harness atomic catalog hot-reload, rollback, concurrency, and zero-network invariants (R2)."""

from __future__ import annotations

import threading

import pytest

from myrm_agent_harness.toolkits.llms.catalog import (
    apply_catalog_overlay,
    catalog_generation,
    get_catalog_snapshot,
    infer_builtin_cloud_facts,
    is_deprecated,
    known_models,
    model_info,
    replace_catalog_snapshot,
    reset_catalog_snapshot,
    resolve_catalog_window,
    rollback_catalog_snapshot,
    temporary_catalog_entries,
)


def test_atomic_overlay_updates_lookup_and_generation_and_supports_rollback() -> None:
    initial_gen = catalog_generation()
    assert model_info("openai/gpt-day0-live-test", "openai") is None

    summary = apply_catalog_overlay(
        {
            "openai/gpt-day0-live-test": {
                "provider": "openai",
                "mode": "chat",
                "max_input_tokens": 512_000,
                "max_output_tokens": 32_000,
                "supports_vision": True,
                "status": "deprecated",
            }
        },
        source="models_dev_swr",
    )
    assert summary.generation == initial_gen + 1
    assert summary.added == 1
    assert summary.removed == 0
    assert summary.source == "models_dev_swr"

    hit = model_info("openai/gpt-day0-live-test", "openai")
    assert hit is not None
    assert hit["max_input_tokens"] == 512_000
    assert is_deprecated(hit) is True
    assert resolve_catalog_window("openai/gpt-day0-live-test", "openai").tokens == 512_000

    # Rollback restores previous valid snapshot cleanly.
    rolled = rollback_catalog_snapshot()
    assert rolled is not None
    assert rolled.removed == 1
    assert model_info("openai/gpt-day0-live-test", "openai") is None


def test_inference_index_tracks_catalog_generation_after_hot_reload() -> None:
    # Before hot reload, unknown brand-new model has no inference candidates.
    assert infer_builtin_cloud_facts("siliconflow/day0-brand-new-xyz-99", "siliconflow") is None

    apply_catalog_overlay(
        {
            "openai/day0-brand-new-xyz-99": {
                "provider": "openai",
                "mode": "chat",
                "max_input_tokens": 256_000,
                "supports_vision": True,
            }
        }
    )
    inferred = infer_builtin_cloud_facts("siliconflow/day0-brand-new-xyz-99", "siliconflow")
    assert inferred is not None
    assert inferred.max_input_tokens == 256_000
    assert inferred.supports_vision is True


def test_invalid_snapshot_is_rejected_and_preserves_current_snapshot() -> None:
    before = get_catalog_snapshot()
    with pytest.raises(ValueError, match="Catalog snapshot rejected"):
        replace_catalog_snapshot({}, min_entries=1)
    with pytest.raises(ValueError, match="Catalog snapshot rejected"):
        replace_catalog_snapshot({"bad": "not-a-mapping"})  # type: ignore[dict-item]

    after = get_catalog_snapshot()
    assert after.generation == before.generation
    assert len(known_models()) == len(before.entries)


def test_temporary_catalog_entries_restores_exact_prior_snapshot() -> None:
    before_gen = catalog_generation()
    with temporary_catalog_entries({"vendor-z/temp-only": {"provider": "vendor-z", "max_input_tokens": 42_000}}):
        assert (model_info("vendor-z/temp-only", "vendor-z") or {})["max_input_tokens"] == 42_000
    assert catalog_generation() == before_gen
    assert model_info("vendor-z/temp-only", "vendor-z") is None

    with temporary_catalog_entries(
        {"vendor-z/pinned-only": {"provider": "vendor-z", "max_input_tokens": 16_000}},
        replace=True,
    ):
        assert (model_info("vendor-z/pinned-only", "vendor-z") or {})["max_input_tokens"] == 16_000
        assert model_info("gpt-4o", "openai") is None
    assert catalog_generation() == before_gen
    assert model_info("gpt-4o", "openai") is not None

    # After scoped test overrides exit, reset_catalog_snapshot realigns generation with the next swap.
    reset_catalog_snapshot()
    reset_gen = catalog_generation()
    assert reset_gen > before_gen
    summary = apply_catalog_overlay({"vendor-z/after-reset": {"provider": "vendor-z", "max_input_tokens": 32_000}})
    assert summary.generation == reset_gen + 1


def test_concurrent_readers_never_see_torn_snapshot_during_hot_reload() -> None:
    errors: list[Exception] = []
    stop = threading.Event()

    def reader() -> None:
        try:
            while not stop.is_set():
                info = model_info("gpt-4o", "openai")
                assert info is not None
                assert isinstance(info.get("max_input_tokens"), int)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    try:
        for idx in range(10):
            apply_catalog_overlay(
                {f"openai/concurrent-test-{idx}": {"provider": "openai", "mode": "chat", "max_input_tokens": 128_000}}
            )
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=5)
        reset_catalog_snapshot()

    assert errors == []
