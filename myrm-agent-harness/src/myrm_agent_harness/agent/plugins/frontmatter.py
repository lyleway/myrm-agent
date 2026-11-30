"""Markdown frontmatter split shared by skill and agent profile files.

[INPUT]
-- utils.clean_yaml::load_clean_yaml (POS: Parse step for skill frontmatter and package manifests that come from a market repository or a local directory the user pointed at.)
-- .rules::MAX_FRONTMATTER_CHARS, FrontmatterBudget, ensure_document_size (POS: the decode ceiling of a header, the total the headers of a package share and the refusal of a document over its ceiling)

[OUTPUT]
-- split_frontmatter: ``---`` delimited YAML header + body → (metadata, description, body); every string of the header is UTF-8 encodable; a header over ``MAX_FRONTMATTER_CHARS``, or one that takes the headers of the package over their total, is refused undecoded.

[POS]
Tiny pure helper for the plugin parser; the writer renders the inverse form itself.
"""

from __future__ import annotations

import logging
import re

from myrm_agent_harness.utils.clean_yaml import load_clean_yaml

from .rules import MAX_FRONTMATTER_CHARS, FrontmatterBudget, ensure_document_size

logger = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def split_frontmatter(text: str, label: str, budget: FrontmatterBudget) -> tuple[dict[str, object], str, str]:
    """Split ``---`` delimited YAML frontmatter from the body.

    Returns ``(metadata, description, pure_content)``. A missing or unparsable
    header yields empty metadata and the whole text as content.

    Raises ``DocumentTooLargeError`` when the header is longer than ``MAX_FRONTMATTER_CHARS`` (naming ``label``, the
    file the text comes from) or when it takes the headers ``budget`` has counted so far over their total: an
    unparsable header is skipped, a header too large to decode refuses the package.
    """
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}, "", text.strip()

    header = match.group(1)
    ensure_document_size(f"The front matter of {label}", len(header), MAX_FRONTMATTER_CHARS, "characters")
    budget.spend(len(header))
    pure_content = text[match.end() :].strip()
    try:
        frontmatter = load_clean_yaml(header)
    except Exception as exc:  # untrusted input: any loader failure degrades to plain content
        logger.warning("Failed to parse frontmatter: %s", exc)
        return {}, "", text.strip()

    if not isinstance(frontmatter, dict):
        return {}, "", pure_content
    raw_description = frontmatter.get("description")
    return frontmatter, raw_description if isinstance(raw_description, str) else "", pure_content
