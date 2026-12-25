"""Tests for wiki query source citation metadata builder."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet, WikiQueryCoverage
from myrm_agent_harness.toolkits.wiki.retrieval.source_citations import (
    build_wiki_query_sources,
    format_evidence_cards_context,
    format_unread_pages_note,
    strip_unread_pages_note,
)


def test_build_wiki_query_sources_uses_live_digest_when_pin_missing(tmp_path: Path) -> None:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    raw_file = structure.raw_dir / "notes.md"
    raw_bytes = b"Live digest fallback"
    raw_file.write_bytes(raw_bytes)
    live_sha = hashlib.sha256(raw_bytes).hexdigest()

    result = QueryResult(
        question="Notes?",
        answer="Note fact",
        related_articles=[],
        confidence_score=0.8,
        source_snippets=[
            SourceSnippet(
                article_path="/concepts/notes.md",
                article_name="notes",
                snippet="Note fact",
                evidence_path="raw/notes.md",
                evidence_content_sha256="",
                evidence_snapshot_status="verified",
            )
        ],
    )

    sources = build_wiki_query_sources(result, structure=structure)
    assert len(sources) == 1
    assert sources[0]["resource_uri"] == f"raw/notes.md@sha256:{live_sha}"


def test_build_wiki_query_sources_prefers_compile_pin_over_live_digest(tmp_path: Path) -> None:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    raw_file = structure.raw_dir / "notes.md"
    raw_file.write_bytes(b"Live changed")

    pinned_sha = "deadbeef" * 8
    result = QueryResult(
        question="Notes?",
        answer="Note fact",
        related_articles=[],
        confidence_score=0.8,
        source_snippets=[
            SourceSnippet(
                article_path="/concepts/notes.md",
                article_name="notes",
                snippet="Note fact",
                evidence_path="raw/notes.md",
                evidence_content_sha256=pinned_sha,
                evidence_snapshot_status="stale",
            )
        ],
    )

    sources = build_wiki_query_sources(result, structure=structure)
    assert sources[0]["resource_uri"] == f"raw/notes.md@sha256:{pinned_sha}"


def test_build_wiki_query_sources_skips_uri_without_evidence_path(tmp_path: Path) -> None:
    """Concept-only snippets must not treat absolute article_path as raw evidence."""
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()

    result = QueryResult(
        question="Concept?",
        answer="Summary",
        related_articles=[],
        confidence_score=0.8,
        source_snippets=[
            SourceSnippet(
                article_path=str(structure.get_concept_file_path("test-concept")),
                article_name="test-concept",
                snippet="Summary",
                section="Compiled Truth",
                level="L2",
            )
        ],
    )

    sources = build_wiki_query_sources(result, structure=structure)
    assert len(sources) == 1
    assert "resource_uri" not in sources[0]


def test_build_wiki_query_sources_emits_superseded_from_uri_when_stale(tmp_path: Path) -> None:
    import json

    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    previous_sha = "deadbeef" * 8
    metadata_path = structure.get_wiki_metadata_path()
    metadata_path.write_text(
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

    result = QueryResult(
        question="Notes?",
        answer="Note fact",
        related_articles=[],
        confidence_score=0.8,
        source_snippets=[
            SourceSnippet(
                article_path="/concepts/notes.md",
                article_name="notes",
                snippet="Note fact",
                evidence_path="raw/notes.md",
                evidence_content_sha256=previous_sha,
                evidence_snapshot_status="stale",
            )
        ],
    )

    sources = build_wiki_query_sources(result, structure=structure)
    assert sources[0]["superseded_from_uri"] == f"raw/notes.md@sha256:{previous_sha}"


def test_build_wiki_query_sources_emits_claim_confidence_when_explicit() -> None:
    result = QueryResult(
        question="Budget?",
        answer="Budget fact",
        related_articles=[],
        confidence_score=0.82,
        source_snippets=[
            SourceSnippet(
                article_path="/concepts/budget.md",
                article_name="budget",
                snippet="Evidence excerpt",
                claim_id="claim.budget",
                claim_text="Budget fact",
                claim_confidence=0.91,
                evidence_path="raw/source.md",
            )
        ],
    )

    sources = build_wiki_query_sources(result)
    assert sources[0]["claim_confidence"] == 0.91


def test_build_wiki_query_sources_omits_fallback_claim_confidence() -> None:
    result = QueryResult(
        question="Budget?",
        answer="Budget fact",
        related_articles=[],
        confidence_score=0.82,
        source_snippets=[
            SourceSnippet(
                article_path="/concepts/budget.md",
                article_name="budget",
                snippet="Budget fact",
                claim_id="claim.budget",
                claim_confidence=0.5,
            )
        ],
    )

    sources = build_wiki_query_sources(result)
    assert "claim_confidence" not in sources[0]


def test_format_evidence_cards_context() -> None:
    base_answer = "## Recent vault context\nSome activity"
    snippets = [
        SourceSnippet(
            article_path="/concepts/billing.md",
            article_name="billing",
            snippet="Exponential backoff retry is applied up to 5 times.",
            evidence_path="raw/billing.md",
            line_range="L40-L48",
            claim_text="Exponential backoff retry policy",
            claim_status="verified",
            claim_confidence=0.95,
        ),
        SourceSnippet(
            article_path="/concepts/legacy_billing.md",
            article_name="legacy_billing",
            snippet="Fixed interval 5s retry.",
            evidence_path="raw/legacy_billing.md",
            line_range="L12-L16",
            claim_status="stale",
            claim_confidence=0.70,
        ),
        SourceSnippet(
            article_path="wiki/assets/order_topology.png",
            article_name="order_topology",
            snippet="Order service microservices architecture diagram.",
            section="Image",
            hit_kind="asset",
            asset_filename="order_topology.png",
        ),
    ]

    formatted = format_evidence_cards_context(base_answer, snippets)

    assert "## Recent vault context" in formatted
    assert "## Evidence Snippets & Line Anchors" in formatted
    assert "--- [Evidence Card: source: raw/billing.md#L40-L48 | status: verified | confidence: 0.95] ---" in formatted
    assert "Claim: Exponential backoff retry policy" in formatted
    assert "Evidence: Exponential backoff retry is applied up to 5 times." in formatted
    assert (
        "--- [Evidence Card: source: raw/legacy_billing.md#L12-L16 | status: stale | confidence: 0.70] ---" in formatted
    )
    assert (
        "--- [Evidence Card: source: wiki/assets/order_topology.png | asset: order_topology.png | section: Image] ---"
        in formatted
    )
    assert "Caption: Order service microservices architecture diagram." in formatted
    assert "[Evidence-Card Answer Contract]" in formatted
    assert "disagree -> show both" in formatted


def test_evidence_card_shows_a_page_in_the_vault_by_its_vault_relative_path(tmp_path: Path) -> None:
    structure = WikiStructure(tmp_path)
    page = structure.concepts_dir / "zebra-herd.md"
    snippet = SourceSnippet(
        article_path=str(page),
        article_name="zebra-herd",
        snippet="Zebras migrate in herds.",
        section="Compiled Truth",
        level="L2",
    )

    formatted = format_evidence_cards_context("Answer.", [snippet], structure=structure)

    assert "--- [Evidence Card: source: wiki/concepts/zebra-herd.md | section: Compiled Truth] ---" in formatted
    assert str(tmp_path) not in formatted


def test_evidence_card_keeps_the_path_of_a_page_outside_the_vault(tmp_path: Path) -> None:
    structure = WikiStructure(tmp_path / "vault")
    outside = tmp_path / "shared" / "handbook.md"
    snippet = SourceSnippet(
        article_path=str(outside),
        article_name="handbook",
        snippet="Onboarding steps.",
        section="Compiled Truth",
        level="L2",
    )

    formatted = format_evidence_cards_context("Answer.", [snippet], structure=structure)

    assert f"--- [Evidence Card: source: {outside.as_posix()} | section: Compiled Truth] ---" in formatted


_UNREAD_HEADING = "## Retrieved pages not read"


def test_the_unread_pages_note_counts_the_pages_read_and_names_the_ones_left_out() -> None:
    note = format_unread_pages_note(WikiQueryCoverage(read=3, unread_pages=("herd-3", "herd-4")))

    assert note == f"{_UNREAD_HEADING}\nRead 3 of 5 retrieved pages. Not read: [[herd-3]], [[herd-4]]"


@pytest.mark.parametrize("coverage", [None, WikiQueryCoverage(read=3), WikiQueryCoverage(read=0)])
def test_there_is_no_unread_pages_note_when_no_retrieved_page_was_left_out(coverage: WikiQueryCoverage | None) -> None:
    assert format_unread_pages_note(coverage) == ""


def test_the_unread_pages_note_names_a_bounded_number_of_pages_and_counts_the_rest() -> None:
    unread = tuple(f"herd-{index:02d}" for index in range(1, 12))

    note = format_unread_pages_note(WikiQueryCoverage(read=1, unread_pages=unread))

    assert note.startswith(f"{_UNREAD_HEADING}\nRead 1 of 12 retrieved pages. Not read: [[herd-01]]")
    assert note.count("[[") == 8
    assert "[[herd-08]]" in note
    assert "[[herd-09]]" not in note
    assert note.endswith("(+3 more)")


def test_the_unread_pages_note_follows_the_retrieved_text_and_precedes_the_evidence_cards() -> None:
    snippets = [SourceSnippet(article_path="/concepts/herd.md", article_name="herd", snippet="Zebras migrate.")]
    coverage = WikiQueryCoverage(read=1, unread_pages=("giraffe",))

    formatted = format_evidence_cards_context("Retrieved text.", snippets, coverage=coverage)

    assert formatted.index("Retrieved text.") < formatted.index(_UNREAD_HEADING)
    assert formatted.index(_UNREAD_HEADING) < formatted.index("## Evidence Snippets & Line Anchors")


def test_evidence_cards_context_without_coverage_has_no_unread_pages_note() -> None:
    snippets = [SourceSnippet(article_path="/concepts/herd.md", article_name="herd", snippet="Zebras migrate.")]

    assert _UNREAD_HEADING not in format_evidence_cards_context("Retrieved text.", snippets)
    assert _UNREAD_HEADING not in format_evidence_cards_context(
        "Retrieved text.", snippets, coverage=WikiQueryCoverage(read=1)
    )


_UNREAD_NOTE_LINE = "Read 1 of 2 retrieved pages. Not read: [[herd-2]]"


@pytest.mark.parametrize(
    "unread",
    [
        pytest.param(("herd-3", "herd-4"), id="two-pages"),
        pytest.param(("留存口径", "渠道成本"), id="chinese-page-names"),
        pytest.param(tuple(f"herd-{index:02d}" for index in range(1, 12)), id="more-pages-than-the-note-names"),
        pytest.param(("table[1]", "[2024] plan"), id="brackets-in-page-names"),
    ],
)
def test_the_stripper_takes_off_the_note_the_renderer_appended(unread: tuple[str, ...]) -> None:
    answer = "Three plans were recorded.\n\nA second paragraph."
    note = format_unread_pages_note(WikiQueryCoverage(read=2, unread_pages=unread))

    stripped = strip_unread_pages_note(f"{answer}\n\n{note}")

    assert stripped == answer
    assert strip_unread_pages_note(stripped) == answer


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty-text"),
        pytest.param("An answer without the note.", id="no-note"),
        pytest.param(f"An answer.\n\n{_UNREAD_HEADING}", id="heading-without-the-line-under-it"),
        pytest.param(
            f"An answer.\n\n{_UNREAD_HEADING}\n{_UNREAD_NOTE_LINE}\n\nMore of the answer.", id="heading-in-the-middle"
        ),
        pytest.param(
            f"An answer.\n\n{_UNREAD_HEADING}\nRead 1 of 2 retrieved pages. Not read: [[herd\n2]]",
            id="page-name-across-lines",
        ),
        pytest.param(
            f"An answer.\n\n{_UNREAD_HEADING}\nRead 1 of 2 retrieved pages. Not read: herd-2", id="pages-without-links"
        ),
        pytest.param(f"An answer.\n{_UNREAD_HEADING}\n{_UNREAD_NOTE_LINE}", id="no-blank-line-before-the-heading"),
        pytest.param(f"{_UNREAD_HEADING}\n{_UNREAD_NOTE_LINE}", id="nothing-before-the-heading"),
    ],
)
def test_the_stripper_leaves_text_that_does_not_end_in_the_note_untouched(text: str) -> None:
    assert strip_unread_pages_note(text) == text


def test_the_stripper_takes_off_only_the_last_note() -> None:
    first = format_unread_pages_note(WikiQueryCoverage(read=1, unread_pages=("herd-2",)))
    last = format_unread_pages_note(WikiQueryCoverage(read=2, unread_pages=("herd-3",)))

    assert strip_unread_pages_note(f"An answer.\n\n{first}\n\n{last}") == f"An answer.\n\n{first}"
