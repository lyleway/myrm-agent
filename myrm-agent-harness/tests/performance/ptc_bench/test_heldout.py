"""The second catalog: well formed, and the synonym lexicon serves it though it was written for another surface."""

from __future__ import annotations

from collections import Counter

from tests.performance.ptc_bench.heldout import HELDOUT_NEGATIVES, HELDOUT_QUERIES, heldout_skills
from tests.performance.ptc_bench.search_probe import measure_heldout


def test_every_request_names_a_tool_its_server_has() -> None:
    tools = {skill.mcp.server: set(skill.mcp.tools) for skill in heldout_skills() if skill.mcp is not None}
    assert len(tools) == 11
    for query in HELDOUT_QUERIES:
        assert query.gold_tool in tools[query.gold_server], query.text


def test_every_tool_is_asked_for_once_and_in_chinese() -> None:
    asked = Counter((query.gold_server, query.gold_tool) for query in HELDOUT_QUERIES)
    assert set(asked.values()) == {1}
    assert len(asked) == 65
    assert {query.kind for query in HELDOUT_QUERIES} == {"zh"}


def test_a_request_is_never_in_english() -> None:
    assert all(not text.isascii() for text in (query.text for query in HELDOUT_QUERIES))
    assert all(not text.isascii() for text in HELDOUT_NEGATIVES)


def test_the_lexicon_serves_a_catalog_it_was_not_written_for() -> None:
    """Floors under what was measured (recall at 5 of 0.89, one false hit at most), far above the 0.40 of the engine without the lexicon."""
    held = measure_heldout()
    assert held.skills == 11 and held.negatives == len(HELDOUT_NEGATIVES)
    assert held.search.recall_at_5 >= 0.80
    assert held.search.recall_at_1 >= 0.75
    assert held.search.no_hit <= 0.15
    assert held.false_hits <= 1
