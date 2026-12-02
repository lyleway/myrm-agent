"""Search quality of the skill catalog: does a query reach the server that holds the tool it is about.

[INPUT]
- .catalog::Query, QUERY_KINDS (POS: the bilingual and identifier queries with their gold server)
- .heldout::HELDOUT_NEGATIVES, HELDOUT_QUERIES, heldout_skills (POS: the second catalog, its Chinese requests and the requests no server serves)
- agent.meta_tools.skills.search.engine::SkillSearchEngine (POS: the lexical search behind skill_search_tool)
- .stats::quantile (POS: an observed value at a share of an ascending sequence)

[OUTPUT]
- SearchRow, measure_search(): recall at 1 and 5, reciprocal rank, no-hit rate and latency of the queries of one kind and one naming style
- HeldoutSearch, measure_heldout(): the same measure on the second catalog, and how many requests nobody serves still get a skill

[POS]
Reads the same engine, with the same index document, that the model's ``skill_search_tool`` reads. A query counts as found
when the skill of its gold server is among the first five results; the tool inside a server is chosen from that server's
documents afterwards and is measured by the volume and nested sections, not here.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass

from myrm_agent_harness.agent.meta_tools.skills.search.engine import SkillSearchEngine
from myrm_agent_harness.backends.skills.types import SkillMetadata
from tests.performance.ptc_bench.catalog import QUERY_KINDS, Query
from tests.performance.ptc_bench.heldout import HELDOUT_NEGATIVES, HELDOUT_QUERIES, heldout_skills
from tests.performance.ptc_bench.stats import quantile

TOP_K = 5
_STYLES = ("all", "snake", "camel")


@dataclass(frozen=True, slots=True)
class SearchRow:
    kind: str
    style: str
    queries: int
    recall_at_1: float
    recall_at_5: float
    mrr: float
    no_hit: float  # share of queries the engine answered with nothing
    latency_ms_p50: float
    latency_ms_p95: float


def _row(
    kind: str, style: str, ranks: Sequence[int | None], no_hit: Sequence[bool], latencies: Sequence[float]
) -> SearchRow:
    n = len(ranks)
    ordered = sorted(latencies)
    return SearchRow(
        kind=kind,
        style=style,
        queries=n,
        recall_at_1=round(sum(rank == 1 for rank in ranks) / n, 3),
        recall_at_5=round(sum(rank is not None for rank in ranks) / n, 3),
        mrr=round(sum(1 / rank for rank in ranks if rank) / n, 3),
        no_hit=round(sum(no_hit) / n, 3),
        latency_ms_p50=round(quantile(ordered, 0.5), 3),
        latency_ms_p95=round(quantile(ordered, 0.95), 3),
    )


def measure_search(skills: Sequence[SkillMetadata], queries: Sequence[Query]) -> list[SearchRow]:
    """One row per query kind and naming style (``all`` pools both styles)."""
    engine = SkillSearchEngine(list(skills))
    skill_of = {skill.mcp.server: skill.name for skill in skills if skill.mcp is not None}
    outcomes: list[tuple[Query, int | None, bool, float]] = []
    for query in queries:
        started = time.perf_counter()
        names = [hit.name for hit in engine.search_bm25(query.text, top_k=TOP_K)]
        elapsed_ms = (time.perf_counter() - started) * 1000
        gold = skill_of[query.gold_server]
        outcomes.append((query, names.index(gold) + 1 if gold in names else None, not names, elapsed_ms))
    rows: list[SearchRow] = []
    for kind in QUERY_KINDS:
        for style in _STYLES:
            group = [o for o in outcomes if o[0].kind == kind and style in ("all", o[0].style)]
            if group:
                rows.append(_row(kind, style, [o[1] for o in group], [o[2] for o in group], [o[3] for o in group]))
    return rows


@dataclass(frozen=True, slots=True)
class HeldoutSearch:
    skills: int
    search: SearchRow  # the Chinese requests of the second catalog
    negatives: int
    false_hits: int  # requests no server serves for which the engine still returned a skill


def measure_heldout() -> HeldoutSearch:
    """The Chinese requests of the second catalog, and the requests no server of it serves."""
    skills = heldout_skills()
    row = next(row for row in measure_search(skills, HELDOUT_QUERIES) if row.style == "all")
    engine = SkillSearchEngine(skills)
    false_hits = sum(bool(engine.search_bm25(text, top_k=TOP_K)) for text in HELDOUT_NEGATIVES)
    return HeldoutSearch(len(skills), row, len(HELDOUT_NEGATIVES), false_hits)
