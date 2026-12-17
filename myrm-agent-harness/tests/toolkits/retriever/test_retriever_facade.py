"""The retriever facade resolves each public name on first access and exports nothing else.

Cross-engine reranking is gone from the package: its entry points stay out of the facade, so a stale import fails
at the import site instead of resolving to a half-removed service.
"""

from __future__ import annotations

import importlib

import pytest

from myrm_agent_harness.toolkits import retriever

RETIRED_NAMES = ("get_reranker_service", "RerankerConfig")


def test_the_lazy_table_and_the_public_names_list_the_same_symbols() -> None:
    assert set(retriever._LAZY_IMPORTS) == set(retriever.__all__)


@pytest.mark.parametrize("name", retriever.__all__)
def test_each_public_name_resolves_to_the_attribute_of_its_defining_module(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An earlier access caches the attribute on the package; drop it so this access takes the lazy path.
    monkeypatch.delattr(retriever, name, raising=False)
    module_path, attribute = retriever._LAZY_IMPORTS[name]

    assert getattr(retriever, name) is getattr(importlib.import_module(module_path), attribute)


@pytest.mark.parametrize("name", RETIRED_NAMES)
def test_retired_reranking_names_are_not_exported(name: str) -> None:
    assert name not in retriever.__all__
    with pytest.raises(AttributeError, match=name):
        getattr(retriever, name)
