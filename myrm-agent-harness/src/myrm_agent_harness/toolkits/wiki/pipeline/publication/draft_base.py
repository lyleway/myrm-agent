"""The page a pending draft was written against.

[INPUT]
- hashlib (POS: standard library digest)
- ..core.structure::WikiStructure (POS: local path of a concept page)

[OUTPUT]
- PageChangedSinceDraftError: approving the draft would replace a page that is no longer the one it was written against
- fingerprint_page_text: fingerprint of the text of a page
- read_page_fingerprint: fingerprint of the concept's local page, ``None`` when it has none
- assert_page_matches_draft_base: the comparison approval makes before it replaces the page

[POS]
Approving a draft replaces the whole page, so an edit made after the draft was written would vanish without a
trace. A draft records the fingerprint of the page it was written against (``None`` when no page existed) and
approval refuses it once the page no longer matches. The fingerprint is a digest of the page text: it asks only
whether the page is the same, so it needs no parsing and cannot fail on a page whose frontmatter is broken.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure


class PageChangedSinceDraftError(ValueError):
    """Raised when a pending draft would replace a page that changed after the draft was written."""


def fingerprint_page_text(text: str) -> str:
    """Fingerprint a page by its text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_page_fingerprint(structure: WikiStructure, concept_name: str) -> str | None:
    """Fingerprint the concept's local page, or ``None`` when it has no page."""
    path = structure.get_concept_file_path(concept_name)
    try:
        # Replacement characters keep a page that is not valid UTF-8 readable: only sameness matters here.
        return fingerprint_page_text(path.read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return None


def assert_page_matches_draft_base(structure: WikiStructure, concept_name: str, base_fingerprint: str | None) -> None:
    """Raise ``PageChangedSinceDraftError`` unless the page is still the one the draft was written against."""
    if read_page_fingerprint(structure, concept_name) != base_fingerprint:
        raise PageChangedSinceDraftError(
            f"'{concept_name}' changed after this draft was written. Regenerate the draft before approving."
        )
