"""Engine-level retrieval evaluation over the fixture corpora.

The vault is built the way the agent builds its own: pages in the concepts directory, indexed lexically, and the
default ``WikiConfig``. Every question goes through ``WikiQueryEngine.query``, which makes no model call, so the
evaluation is offline and deterministic. Results are kept per question and summarized per group, never averaged
over groups: one writing family getting worse is hidden by a mean.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer
from myrm_agent_harness.toolkits.wiki.retrieval.query import WikiQueryEngine

from .corpus_types import Family, FixturePage, FixtureQuery, Kind

TOP_K = 5


@dataclass(frozen=True, slots=True)
class Vault:
    structure: WikiStructure
    engine: WikiQueryEngine


@dataclass(frozen=True, slots=True)
class Outcome:
    query: FixtureQuery
    rank: int | None  # 1-based position of the expected page among the cited pages
    refused: bool

    @property
    def wrong(self) -> bool:
        """A relevant question not answered from its page in the top results, or any other question answered."""
        if self.query.kind is Kind.RELEVANT:
            return self.refused or self.rank is None or self.rank > TOP_K
        return not self.refused


@dataclass(frozen=True, slots=True)
class GroupStats:
    total: int = 0
    hit_at_1: int = 0
    hit_at_3: int = 0
    hit_at_5: int = 0
    accepted: int = 0  # not refused, so pages were cited as evidence
    wrong: int = 0

    def add(self, outcome: Outcome) -> GroupStats:
        rank = outcome.rank
        return GroupStats(
            total=self.total + 1,
            hit_at_1=self.hit_at_1 + (rank is not None and rank <= 1),
            hit_at_3=self.hit_at_3 + (rank is not None and rank <= 3),
            hit_at_5=self.hit_at_5 + (rank is not None and rank <= TOP_K),
            accepted=self.accepted + (not outcome.refused),
            wrong=self.wrong + outcome.wrong,
        )


Summary = dict[tuple[Kind, Family], GroupStats]


async def build_vault(root: Path, pages: Sequence[FixturePage]) -> Vault:
    structure = WikiStructure(root)
    structure.ensure_structure()
    config = WikiConfig()
    indexer = WikiIndexer(structure, config)
    for page in pages:
        structure.get_concept_file_path(page.name).write_text(page.body, encoding="utf-8")
        await indexer.upsert(page.name, page.body)
    return Vault(structure, WikiQueryEngine(llm=MagicMock(), structure=structure, config=config, indexer=indexer))


async def evaluate(vault: Vault, queries: Iterable[FixtureQuery]) -> list[Outcome]:
    outcomes: list[Outcome] = []
    for query in queries:
        result = await vault.engine.query(query.text)
        cited = [Path(article).stem for article in result.related_articles]
        rank = None
        if query.expected_page is not None:
            expected = vault.structure.get_concept_file_path(query.expected_page).stem
            rank = cited.index(expected) + 1 if expected in cited else None
        outcomes.append(Outcome(query, rank, result.refused))
    return outcomes


def summarize(outcomes: Iterable[Outcome]) -> Summary:
    summary: Summary = defaultdict(GroupStats)
    for outcome in outcomes:
        key = (outcome.query.kind, outcome.query.family)
        summary[key] = summary[key].add(outcome)
    return dict(summary)


def format_report(summary: Summary) -> str:
    """One line per group, the distribution a maintainer reads when a gate turns red."""
    return "\n".join(
        f"{kind}/{family}: n={stats.total} hit@1={stats.hit_at_1} hit@3={stats.hit_at_3} "
        f"hit@5={stats.hit_at_5} accepted={stats.accepted} wrong={stats.wrong}"
        for (kind, family), stats in sorted(summary.items())
    )
