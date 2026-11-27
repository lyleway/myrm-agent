"""Retrieval quality gate over the fixture corpora, per question kind, writing family, language and split.

The agent's own retrieval is evaluated: ``WikiQueryEngine.query`` with the default ``WikiConfig`` over a lexically
indexed vault. A question the engine gets wrong is a relevant one it does not answer from its page in the top
results, or an irrelevant or neighbor one it answers at all. Each (language, kind) has a share of its questions
that may be wrong, applied to every writing family and to both splits; a change that makes a group worse than its
share turns the gate red and, if it is a deliberate trade, moves that one number in the same commit with its reason.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer

from .benchmark import build_vault, evaluate, format_report, summarize
from .corpus import build_pages, build_queries
from .corpus_types import Family, Kind, Lang, Split

# The engine answers every neighbor question and every Chinese irrelevant one today: a share of 1.0 leaves those
# groups unprotected until a non-empty retrieval can be refused. A relevant question is always answered from its
# page, and an English irrelevant one never is.
_MAX_WRONG_SHARE: dict[tuple[Lang, Kind], float] = {
    (Lang.EN, Kind.RELEVANT): 0.0,
    (Lang.EN, Kind.NEIGHBOR): 1.0,
    (Lang.EN, Kind.IRRELEVANT): 0.0,
    (Lang.ZH, Kind.RELEVANT): 0.0,
    (Lang.ZH, Kind.NEIGHBOR): 1.0,
    (Lang.ZH, Kind.IRRELEVANT): 1.0,
}


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", list(Lang))
async def test_no_group_of_questions_gets_more_wrong_answers_than_its_share(lang: Lang, tmp_path: Path) -> None:
    vault = await build_vault(tmp_path, build_pages(lang))
    outcomes = await evaluate(vault, build_queries(lang))

    for split in Split:
        summary = summarize(outcome for outcome in outcomes if outcome.query.split is split)
        for kind in Kind:
            for family in Family:
                stats = summary[(kind, family)]
                allowed = _MAX_WRONG_SHARE[(lang, kind)] * stats.total
                assert stats.wrong <= allowed, (
                    f"{lang}/{split}/{kind}/{family}: {stats.wrong} of {stats.total} wrong, at most {allowed:g} allowed\n"
                    f"{format_report(summary)}"
                )


@pytest.mark.asyncio
async def test_the_page_that_repeats_a_term_most_is_found_first(tmp_path: Path) -> None:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    indexer = WikiIndexer(structure, WikiConfig())
    # Same length, more mentions: the page that repeats the term most is the best match by construction.
    for mentions in range(1, 13):
        body = "kelvin " * mentions + "plain " * (24 - mentions)
        await indexer.upsert(f"Page{mentions:02d}", f"## Compiled Truth\n{body}\n")

    best_name, _score = (await indexer.search("kelvin", limit=3))[0]

    assert best_name == "Page12"
