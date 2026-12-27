"""Tests for the citation builder and the evidence-card formatter beyond the common path.

Covers repeated, sparse, claim, asset and scoped sources.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet
from myrm_agent_harness.toolkits.wiki.retrieval.source_citations import (
    attach_wiki_scope_id,
    build_wiki_query_sources,
    format_evidence_cards_context,
)

_CARDS_TITLE = "## Evidence Snippets & Line Anchors"
_NOTES_PAGE = "/concepts/notes.md"


def _result(snippets: list[SourceSnippet], related: list[str] | None = None) -> QueryResult:
    return QueryResult(
        question="Q",
        answer="A",
        related_articles=related or [],
        confidence_score=0.8,
        source_snippets=snippets,
    )


def _notes_snippet(
    snippet: str,
    *,
    evidence_path: str = "",
    evidence_content_sha256: str = "",
    evidence_snapshot_status: str = "",
) -> SourceSnippet:
    return SourceSnippet(
        article_path=_NOTES_PAGE,
        article_name="notes",
        snippet=snippet,
        section="Compiled Truth",
        level="L2",
        evidence_path=evidence_path,
        evidence_content_sha256=evidence_content_sha256,
        evidence_snapshot_status=evidence_snapshot_status,
    )


def test_a_section_cited_twice_is_one_source_that_takes_the_later_snippet_and_evidence(tmp_path: Path) -> None:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    previous_sha = "deadbeef" * 8
    structure.get_wiki_metadata_path().write_text(
        json.dumps(
            {
                "raw_supersede": {
                    "raw/notes.md": {
                        "previous_sha256": previous_sha,
                        "current_sha256": "feedface" * 8,
                        "reason": "supersede",
                        "superseded_at": "2020-01-01T00:00:00+00:00",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    first = _notes_snippet("First reading.")
    later = _notes_snippet(
        "Later reading.",
        evidence_path="raw/notes.md",
        evidence_content_sha256=previous_sha,
        evidence_snapshot_status="stale",
    )

    (source,) = build_wiki_query_sources(_result([first, later]), structure=structure)

    assert source["snippet"] == "Later reading."
    assert source["snapshot_status"] == "stale"
    assert source["resource_uri"] == f"raw/notes.md@sha256:{previous_sha}"
    assert source["superseded_from_uri"] == f"raw/notes.md@sha256:{previous_sha}"


def test_a_repeat_without_text_leaves_the_earlier_snippet_in_place() -> None:
    first = _notes_snippet("First reading.")
    repeat = _notes_snippet("")

    (source,) = build_wiki_query_sources(_result([first, repeat]))

    assert source["snippet"] == "First reading."


def test_a_related_page_listed_twice_is_cited_once() -> None:
    sources = build_wiki_query_sources(_result([], related=["herd.md", "herd.md"]))

    assert [(source["path"], source["filename"]) for source in sources] == [("herd.md", "herd")]


def test_a_page_read_with_no_excerpt_is_still_a_source() -> None:
    stub = SourceSnippet(
        article_path="/concepts/stub.md", article_name="stub", snippet="", section="Overview", level="L2"
    )
    budget = SourceSnippet(
        article_path="/concepts/budget.md", article_name="budget", snippet="Budget fact.", section="Budget", level="L2"
    )

    sources = build_wiki_query_sources(_result([stub, budget]))

    assert [source["path"] for source in sources] == ["/concepts/stub.md", "/concepts/budget.md"]


def test_an_unread_related_page_is_no_source_when_a_read_page_has_no_excerpt() -> None:
    stub = SourceSnippet(
        article_path="/concepts/stub.md", article_name="stub", snippet="", section="Overview", level="L2"
    )

    sources = build_wiki_query_sources(_result([stub], related=["/concepts/unread.md"]))

    assert [source["path"] for source in sources] == ["/concepts/stub.md"]


def test_an_image_without_a_caption_is_no_source() -> None:
    chart = SourceSnippet(
        article_path="wiki/assets/chart.png",
        article_name="chart",
        snippet="",
        section="Image",
        level="L2",
        hit_kind="asset",
        asset_filename="chart.png",
    )

    assert build_wiki_query_sources(_result([chart])) == []


def test_a_claim_snippet_reports_its_status_and_line_range() -> None:
    claim = SourceSnippet(
        article_path="/concepts/budget.md",
        article_name="budget",
        snippet="Budget fact",
        claim_id="claim.budget",
        evidence_path="raw/budget.md",
        line_range="L3-L5",
        claim_status="verified",
    )

    (source,) = build_wiki_query_sources(_result([claim]))

    assert source["claim_status"] == "verified"
    assert source["line_range"] == "L3-L5"
    assert source["source_key"] == "kb:LLM-Wiki:/concepts/budget.md:claim:claim.budget:evidence:raw/budget.md:L3-L5"


def test_an_asset_hit_is_cited_by_its_file_name() -> None:
    asset = SourceSnippet(
        article_path="wiki/assets/order_topology.png",
        article_name="order_topology",
        snippet="Order service architecture diagram.",
        hit_kind="asset",
        asset_filename="order_topology.png",
    )

    (source,) = build_wiki_query_sources(_result([asset]))

    assert source["source_key"] == "kb:LLM-Wiki:asset:order_topology.png"
    assert source["hit_kind"] == "asset"
    assert source["asset_filename"] == "order_topology.png"


def test_a_blank_scope_leaves_the_sources_untouched() -> None:
    sources: list[dict[str, object]] = [{"path": "herd.md"}]

    assert attach_wiki_scope_id(sources, None) is sources
    assert attach_wiki_scope_id(sources, "  ") is sources


def test_a_scope_is_attached_to_copies_of_the_sources() -> None:
    sources: list[dict[str, object]] = [{"path": "herd.md"}, {"path": "zebra.md", "agent_id": "old"}]

    scoped = attach_wiki_scope_id(sources, " agent-7 ")

    assert [entry["agent_id"] for entry in scoped] == ["agent-7", "agent-7"]
    assert sources == [{"path": "herd.md"}, {"path": "zebra.md", "agent_id": "old"}]


def test_a_snippet_without_text_or_claim_gets_no_evidence_card() -> None:
    empty = SourceSnippet(article_path="/concepts/herd.md", article_name="herd", snippet="")

    text = format_evidence_cards_context("Answer.", [empty])

    assert _CARDS_TITLE not in text
    assert text.startswith("Answer.")


@pytest.mark.parametrize(
    ("claim_status", "shown_status"),
    [
        pytest.param("", "stale", id="the-snapshot-status-fills-in"),
        pytest.param("verified", "verified", id="the-claim-status-wins"),
    ],
)
def test_the_card_header_shows_one_status(claim_status: str, shown_status: str) -> None:
    snippet = SourceSnippet(
        article_path="/concepts/herd.md",
        article_name="herd",
        snippet="Zebras migrate.",
        evidence_path="raw/herd.md",
        claim_status=claim_status,
        evidence_snapshot_status="stale",
    )

    text = format_evidence_cards_context("Answer.", [snippet])

    assert f"--- [Evidence Card: source: raw/herd.md | status: {shown_status}] ---\nZebras migrate." in text


def test_a_snippet_with_no_source_or_status_is_a_card_without_header() -> None:
    bare = SourceSnippet(article_path="", article_name="", snippet="Zebras migrate.")

    text = format_evidence_cards_context("", [bare])

    assert f"{_CARDS_TITLE}\nZebras migrate." in text
    assert "[Evidence Card:" not in text
