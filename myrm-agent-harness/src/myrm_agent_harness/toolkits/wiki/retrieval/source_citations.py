"""Wiki query citation metadata and model-facing context text for chat and memory_search.

[INPUT]
- ..core.types::QueryResult, SourceSnippet, WikiQueryCoverage (POS: Wiki toolkit type definitions)
- ..core.structure::WikiStructure (POS: optional vault paths for live digest fallback and vault-relative card paths)
- ..core.claims_contract::build_evidence_resource_uri (POS: portable resource URI builder)

[OUTPUT]
- build_wiki_query_sources: Deduplicated LLM-Wiki source dicts for SSE metadata (`snippet` raw excerpt, `claim_text`, `claim_confidence`, `resource_uri` / `superseded_from_uri` when `evidence_path` is set).
- attach_wiki_scope_id: Inject logical agent scope into wiki source metadata.
- format_evidence_cards_context: The retrieval context a model reads, with line-anchored evidence cards and the answer contract.
- UNREAD_PAGES_TITLE: Heading of the unread-pages note, the one definition the renderer and the stripper share.
- format_unread_pages_note: The note that names the retrieved pages an answer text was not built from.
- strip_unread_pages_note: Removes that note from the end of a text it was appended to, so a saved draft never carries it.

[POS]
Shared by wiki_query_tool, the memory_search wiki corpus and the chat quick lane: citation builder and the text those hand to a model or a person.
Keeps the memory toolkit free of LangChain tool module dependencies.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.types import QueryResult, SourceSnippet, WikiQueryCoverage

if TYPE_CHECKING:
    from ..core.structure import WikiStructure


def resolve_snippet_kb_name(snip: SourceSnippet, structure: WikiStructure | None) -> str:
    """Resolve knowledge base name for a snippet, checking mounted public wikis."""
    if not structure:
        return "LLM-Wiki"
    resolved_path = structure.resolve_concept_file_path(snip.article_path)
    if resolved_path is not None:
        for p_dir in structure.public_dirs:
            try:
                if resolved_path.is_relative_to(p_dir):
                    labels = getattr(structure, "public_dir_labels", None)
                    if isinstance(labels, dict):
                        if str(p_dir) in labels:
                            return str(labels[str(p_dir)])
                        try:
                            resolved_p_str = str(p_dir.resolve())
                            if resolved_p_str in labels:
                                return str(labels[resolved_p_str])
                        except OSError:
                            pass
                        for l_k, l_v in labels.items():
                            try:
                                if Path(l_k).resolve() == p_dir.resolve():
                                    return str(l_v)
                            except OSError:
                                pass
                        if p_dir.name in labels:
                            return str(labels[p_dir.name])
                    meta_file = p_dir / ".kb_meta.json"
                    if meta_file.exists():
                        import json

                        try:
                            meta = json.loads(meta_file.read_text(encoding="utf-8"))
                            if isinstance(meta, dict) and meta.get("name"):
                                return str(meta["name"])
                        except Exception:
                            pass
                    purpose_file = p_dir / "wiki" / "purpose.md"
                    if purpose_file.exists():
                        try:
                            for line in purpose_file.read_text(encoding="utf-8").splitlines()[:5]:
                                if line.strip().startswith("# "):
                                    title = line.strip().lstrip("# ").strip()
                                    if title:
                                        return title
                        except Exception:
                            pass
                    return p_dir.name
            except (ValueError, AttributeError):
                continue
    return "LLM-Wiki"


def wiki_source_dedup_key(snip: SourceSnippet, kb_name: str = "LLM-Wiki") -> str:
    if snip.hit_kind == "asset" and snip.asset_filename:
        return f"kb:{kb_name}:asset:{snip.asset_filename}"
    if snip.claim_id and snip.evidence_path:
        return f"kb:{kb_name}:{snip.article_path}:claim:{snip.claim_id}:evidence:{snip.evidence_path}:{snip.line_range}"
    return f"kb:{kb_name}:{snip.article_path}:{snip.section}:{snip.level}"


def _evidence_resource_uri_for_snippet(
    snip: SourceSnippet,
    *,
    structure: WikiStructure | None,
) -> str:
    from ..core.claims_contract import build_evidence_resource_uri

    source_path = (snip.evidence_path or "").strip()
    if not source_path:
        return ""
    return build_evidence_resource_uri(
        source_path,
        snip.evidence_content_sha256,
        structure=structure,
    )


def _superseded_from_uri_for_snippet(
    snip: SourceSnippet,
    *,
    structure: WikiStructure | None,
) -> str:
    from ..core.claims_contract import lookup_raw_supersede_uri

    evidence_path = (snip.evidence_path or "").strip()
    if (snip.evidence_snapshot_status or "").strip() != "stale" or not evidence_path:
        return ""
    return lookup_raw_supersede_uri(structure, evidence_path)


def wiki_source_entry(
    snip: SourceSnippet,
    *,
    confidence_score: float,
    structure: WikiStructure | None = None,
) -> dict[str, object]:
    display_name = snip.article_name or Path(snip.article_path).stem or "wiki-source"
    kb_name = resolve_snippet_kb_name(snip, structure)
    entry: dict[str, object] = {
        "type": "knowledge",
        "kb_name": kb_name,
        "filename": display_name,
        "score": confidence_score,
        "path": snip.article_path,
        "source_key": wiki_source_dedup_key(snip, kb_name=kb_name),
    }
    if snip.snippet:
        entry["snippet"] = snip.snippet
    if snip.section:
        entry["section"] = snip.section
    if snip.level:
        entry["level"] = snip.level
    if snip.claim_id:
        entry["claim_id"] = snip.claim_id
    if snip.claim_text:
        entry["claim_text"] = snip.claim_text
    if snip.evidence_path:
        entry["evidence_path"] = snip.evidence_path
    if snip.line_range:
        entry["line_range"] = snip.line_range
    if snip.claim_status:
        entry["claim_status"] = snip.claim_status
    if snip.claim_confidence > 0.0 and snip.claim_confidence != 0.5:
        entry["claim_confidence"] = snip.claim_confidence
    if snip.evidence_snapshot_status:
        entry["snapshot_status"] = snip.evidence_snapshot_status
    if snip.article_path:
        from ..core.fact_trust_contract import (
            infer_fact_status_from_path,
        )

        entry["fact_status"] = infer_fact_status_from_path(snip.article_path).value
    uri = _evidence_resource_uri_for_snippet(snip, structure=structure)
    if uri:
        entry["resource_uri"] = uri
    superseded_uri = _superseded_from_uri_for_snippet(snip, structure=structure)
    if superseded_uri:
        entry["superseded_from_uri"] = superseded_uri
    if snip.hit_kind == "asset":
        entry["hit_kind"] = "asset"
    if snip.asset_filename:
        entry["asset_filename"] = snip.asset_filename
    return entry


def _is_read_source(entry: dict[str, object]) -> bool:
    """Whether an entry is material the query read: a snippet, a claim, or a page (an image asset is not a page)."""
    return bool(
        entry.get("snippet")
        or entry.get("claim_id")
        or (entry.get("level") == "L2" and entry.get("hit_kind") != "asset")
    )


def build_wiki_query_sources(
    result: QueryResult,
    *,
    structure: WikiStructure | None = None,
) -> list[dict[str, object]]:
    """Build deduplicated LLM-Wiki citation metadata from a query result."""
    sources_by_key: dict[str, dict[str, object]] = {}
    ordered_keys: list[str] = []

    for snip in result.source_snippets:
        kb_name = resolve_snippet_kb_name(snip, structure)
        key = wiki_source_dedup_key(snip, kb_name=kb_name)
        if key in sources_by_key:
            entry = sources_by_key[key]
            if snip.snippet:
                entry["snippet"] = snip.snippet
            if snip.evidence_snapshot_status:
                entry["snapshot_status"] = snip.evidence_snapshot_status
            uri = _evidence_resource_uri_for_snippet(snip, structure=structure)
            if uri:
                entry["resource_uri"] = uri
            superseded_uri = _superseded_from_uri_for_snippet(snip, structure=structure)
            if superseded_uri:
                entry["superseded_from_uri"] = superseded_uri
            continue
        sources_by_key[key] = wiki_source_entry(
            snip,
            confidence_score=result.confidence_score,
            structure=structure,
        )
        ordered_keys.append(key)

    snippet_paths = {snip.article_path for snip in result.source_snippets}
    for path_str in result.related_articles:
        if path_str in snippet_paths:
            continue
        dummy_snip = SourceSnippet(article_path=path_str, article_name="", snippet="")
        rel_kb_name = resolve_snippet_kb_name(dummy_snip, structure)
        path_key = f"kb:{rel_kb_name}:{path_str}::L2"
        if path_key in sources_by_key:
            continue
        path = Path(path_str)
        sources_by_key[path_key] = {
            "type": "knowledge",
            "kb_name": rel_kb_name,
            "filename": path.stem,
            "score": result.confidence_score,
            "path": path_str,
            "source_key": path_key,
        }
        ordered_keys.append(path_key)

    # A page the query read stays a source even with no excerpt, so the sources name every page the answer was built
    # from. The related-article fallback applies only when the query read nothing.
    has_read_sources = any(_is_read_source(sources_by_key[k]) for k in ordered_keys)
    return [
        sources_by_key[key]
        for key in ordered_keys
        if _is_read_source(sources_by_key[key]) or (not has_read_sources and key.endswith("::L2"))
    ]


def attach_wiki_scope_id(
    sources: list[dict[str, object]],
    wiki_scope_id: str | None,
) -> list[dict[str, object]]:
    """Attach logical agent scope for wiki asset HTTP URLs."""
    scope = (wiki_scope_id or "").strip()
    if not scope:
        return sources
    scoped: list[dict[str, object]] = []
    for source in sources:
        entry = dict(source)
        entry["agent_id"] = scope
        scoped.append(entry)
    return scoped


_EVIDENCE_CARD_INSTRUCTION = (
    "\n\n[Evidence-Card Answer Contract]\n"
    "- Ground every factual statement in the retrieved snippets with a source reference (e.g. `[source: file.md#Lxx-Lyy]`).\n"
    "- If different sources or notes disagree or present conflicting rules/versions, present BOTH perspectives clearly (`disagree -> show both`).\n"
    "- If the vault contains no relevant facts for a part of the question, honestly state that it is not documented in the vault rather than guessing or filling gaps from general knowledge alone."
)


# More unread pages than this are counted instead of named, so the note stays short whatever the page limit is.
_UNREAD_PAGES_NAMED = 8

UNREAD_PAGES_TITLE = "## Retrieved pages not read"

# The line under the title, as `format_unread_pages_note` writes it; the round-trip tests keep the two in step.
_UNREAD_PAGES_LINE_RE = re.compile(r"Read \d+ of \d+ retrieved pages\. Not read: \[\[.+\]\](?: \(\+\d+ more\))?")


def format_unread_pages_note(coverage: WikiQueryCoverage | None) -> str:
    """Name the retrieved pages an answer text lacks, so a fact missing from it reads as unread, not absent.

    Two readers get this note: the model that reads a tool result and the person who reads the chat quick lane's
    answer. It only reports; whether an answer needs a caveat is left to the reader. Empty when the text was built
    from every retrieved page. `strip_unread_pages_note` takes it off again.
    """
    if coverage is None or not coverage.unread_pages:
        return ""
    named = ", ".join(f"[[{name}]]" for name in coverage.unread_pages[:_UNREAD_PAGES_NAMED])
    unnamed = len(coverage.unread_pages) - _UNREAD_PAGES_NAMED
    suffix = f" (+{unnamed} more)" if unnamed > 0 else ""
    return (
        f"{UNREAD_PAGES_TITLE}\nRead {coverage.read} of {coverage.retrieved} retrieved pages. Not read: {named}{suffix}"
    )


def strip_unread_pages_note(text: str) -> str:
    """Remove the note `format_unread_pages_note` left at the end of `text`, with the blank line before it.

    Only a last block shaped exactly like the note goes: the same heading earlier in the text, or a page name broken
    across lines, leaves `text` as it was.
    """
    head, separator, note = text.rpartition(f"\n\n{UNREAD_PAGES_TITLE}\n")
    if separator and _UNREAD_PAGES_LINE_RE.fullmatch(note):
        return head
    return text


def format_evidence_cards_context(
    base_answer: str,
    snippets: list[SourceSnippet],
    *,
    structure: WikiStructure | None = None,
    coverage: WikiQueryCoverage | None = None,
) -> str:
    """Format retrieval answer with structured line-level evidence anchors and response contract.

    Injects explicit line range anchors and confidence/status indicators before snippets,
    guaranteeing deterministic citation capabilities and honest conflict disclosure. When `coverage` shows retrieved
    pages the answer was not built from, an unread-pages note follows the answer.
    """
    card_sections: list[str] = []

    for snip in snippets:
        if not snip.snippet and not snip.claim_text:
            continue

        header_parts: list[str] = []
        doc_path = snip.evidence_path or snip.article_path
        if doc_path:
            norm_path = doc_path.replace("\\", "/")
            if structure is not None:
                # A page inside the vault is cited by its vault-relative path, so the model never sees the host layout.
                page_path = Path(norm_path)
                if page_path.is_absolute() and page_path.is_relative_to(structure.base_dir):
                    norm_path = page_path.relative_to(structure.base_dir).as_posix()
            if snip.line_range:
                header_parts.append(f"source: {norm_path}#{snip.line_range}")
            else:
                header_parts.append(f"source: {norm_path}")

        if snip.claim_status:
            header_parts.append(f"status: {snip.claim_status}")
        elif snip.evidence_snapshot_status:
            header_parts.append(f"status: {snip.evidence_snapshot_status}")

        if snip.claim_confidence > 0.0 and snip.claim_confidence != 0.5:
            header_parts.append(f"confidence: {snip.claim_confidence:.2f}")

        if snip.hit_kind == "asset" and snip.asset_filename:
            header_parts.append(f"asset: {snip.asset_filename}")
        if snip.section:
            header_parts.append(f"section: {snip.section}")

        header = " | ".join(header_parts)
        if snip.hit_kind == "asset" and snip.snippet:
            text_body = f"Caption: {snip.snippet.strip()}"
        elif snip.claim_text and snip.snippet and snip.snippet.strip() != snip.claim_text.strip():
            text_body = f"Claim: {snip.claim_text.strip()}\nEvidence: {snip.snippet.strip()}"
        else:
            text_body = (snip.snippet or snip.claim_text or "").strip()

        if header:
            card_sections.append(f"--- [Evidence Card: {header}] ---\n{text_body}")
        else:
            card_sections.append(text_body)

    parts: list[str] = []
    trimmed_base = (base_answer or "").strip()
    if trimmed_base:
        parts.append(trimmed_base)

    if unread_note := format_unread_pages_note(coverage):
        parts.append(unread_note)

    if card_sections:
        parts.append("## Evidence Snippets & Line Anchors\n" + "\n\n".join(card_sections))

    parts.append(_EVIDENCE_CARD_INSTRUCTION)
    return "\n\n".join(parts)
