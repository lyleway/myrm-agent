"""The embed window table and the model catalog agree on the models both list.

The table is the second place a model's window is written down; without these checks a model the catalog gained in a
sync is missing from it and falls back to the 512-token default, so an input of 513 tokens or more is refused for a
model that takes 32,000.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.llms.catalog import known_models, model_facts
from myrm_agent_harness.toolkits.retriever.embedding.window_policy import (
    DEFAULT_MAX_INPUT_TOKENS,
    KNOWN_MODEL_MAX_INPUT_TOKENS,
    EmbedWindowPolicy,
)

# Voyage serves these through endpoints of their own (contextualized chunks, images), which the text embeddings
# transport does not call: they have no row and keep the conservative default.
_OTHER_ENDPOINT_PREFIXES = ("voyage-context-", "voyage-multimodal-")


def _voyage_models_of_the_embeddings_endpoint() -> list[tuple[str, int]]:
    models: list[tuple[str, int]] = []
    for key, info in known_models().items():
        window = info.get("max_input_tokens")
        if info.get("provider") != "voyage" or info.get("mode") != "embedding" or not isinstance(window, int):
            continue
        model = key.removeprefix("voyage/")
        if not model.startswith(_OTHER_ENDPOINT_PREFIXES):
            models.append((model, window))
    return sorted(models)


def _rows_the_catalog_also_lists() -> list[tuple[str, int, int]]:
    rows: list[tuple[str, int, int]] = []
    for model, window in sorted(KNOWN_MODEL_MAX_INPUT_TOKENS.items()):
        for candidate in (model, f"voyage/{model}"):
            facts = model_facts(candidate)
            listed = facts.get("max_input_tokens") if facts is not None and facts.get("mode") == "embedding" else None
            if isinstance(listed, int):
                rows.append((model, window, listed))
                break
    return rows


@pytest.mark.parametrize(("model", "window"), _voyage_models_of_the_embeddings_endpoint())
def test_every_voyage_embedding_model_the_catalog_lists_has_its_window(model: str, window: int) -> None:
    assert EmbedWindowPolicy.for_model(f"voyage/{model}").max_input_tokens == window


@pytest.mark.parametrize(("model", "window", "listed"), _rows_the_catalog_also_lists())
def test_a_row_the_catalog_also_lists_states_the_catalog_window(model: str, window: int, listed: int) -> None:
    assert window == listed


def test_the_voyage_generation_in_use_is_not_left_at_the_default() -> None:
    for model in ("voyage-4", "voyage-4-lite", "voyage-4-large", "voyage-3.5", "voyage-3.5-lite"):
        assert EmbedWindowPolicy.for_model(f"voyage/{model}").max_input_tokens > DEFAULT_MAX_INPUT_TOKENS, model


def test_a_model_no_table_knows_keeps_the_conservative_default() -> None:
    assert EmbedWindowPolicy.for_model("voyage/voyage-context-3").max_input_tokens == DEFAULT_MAX_INPUT_TOKENS
    assert EmbedWindowPolicy.for_model("someone/new-model").max_input_tokens == DEFAULT_MAX_INPUT_TOKENS
