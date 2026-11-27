"""What a question costs, however the vault is filled.

The cost of a question follows what it finds, never what the vault holds besides: no listing of the vault and no
page read for a page the answer does not use. Counting calls and files, not seconds, keeps the check
deterministic on a busy machine.
"""

from __future__ import annotations

import builtins
import io
import os
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure

from .benchmark import Vault, build_vault
from .corpus import build_pages, build_queries
from .corpus_types import Family, FixturePage, Kind, Lang

_FILLER_PAGES = 200
_FILLER_PREFIX = "filler-"


def _questions() -> list[str]:
    """One subject asked in every writing family, a head noun the vault lacks, and a topic it knows nothing of."""
    queries = build_queries(Lang.EN)
    relevant = [query for query in queries if query.kind is Kind.RELEVANT][: len(Family)]
    neighbor = next(query for query in queries if query.kind is Kind.NEIGHBOR)
    irrelevant = next(query for query in queries if query.kind is Kind.IRRELEVANT)
    return [query.text for query in (*relevant, neighbor, irrelevant)]


def _filler_pages() -> list[FixturePage]:
    """Pages no question shares a word with, so a question that reads one has gone through the whole vault."""
    return [
        FixturePage(f"Filler {number:03d}", f"## Compiled Truth\nzqfiller{number:03d} lorem ipsum dolor.\n")
        for number in range(_FILLER_PAGES)
    ]


@pytest.fixture
def opened_files(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Every file opened by path while the test runs, whether through ``Path`` or ``open``."""
    opened: list[Path] = []
    real_open = io.open

    def recording_open(file: str | os.PathLike[str], *args: object, **kwargs: object) -> object:
        opened.append(Path(file))
        return real_open(file, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(io, "open", recording_open)
    monkeypatch.setattr(builtins, "open", recording_open)
    return opened


async def _pages_read(vault: Vault, question: str, opened: list[Path]) -> list[str]:
    opened.clear()
    await vault.engine.query(question)
    pages_dir = vault.structure.concepts_dir
    return sorted({path.name for path in opened if path.is_relative_to(pages_dir)})


@pytest.mark.asyncio
async def test_a_question_reads_none_of_the_pages_it_does_not_find(tmp_path: Path, opened_files: list[Path]) -> None:
    vault = await build_vault(tmp_path, [*build_pages(Lang.EN), *_filler_pages()])

    pages_read = {question: await _pages_read(vault, question, opened_files) for question in _questions()}

    assert any(pages_read.values()), "no question found a page, so nothing was checked"
    for question, names in pages_read.items():
        assert not [name for name in names if name.startswith(_FILLER_PREFIX)], question


@pytest.mark.asyncio
async def test_a_question_does_not_list_the_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vault = await build_vault(tmp_path, build_pages(Lang.EN))
    listings: list[WikiStructure] = []
    list_concepts = WikiStructure.list_concepts

    def counting_list_concepts(self: WikiStructure) -> list[Path]:
        listings.append(self)
        return list_concepts(self)

    monkeypatch.setattr(WikiStructure, "list_concepts", counting_list_concepts)

    for question in _questions():
        await vault.engine.query(question)

    assert not listings
