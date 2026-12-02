"""Synonym Expander

Expands queries with synonyms and related terms for improved recall.
Supports both English technical terms and Chinese semantic mappings.
Loads mappings from ``config/synonyms.yaml``.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .config_loader import ConfigLoader, Synonyms

logger = logging.getLogger(__name__)

_CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")
MAX_VARIANTS = 5


def _term_in_query(term: str, query: str) -> bool:
    """Match whole terms only — avoid substring hits like auth inside authenticate."""
    if _CJK_CHAR.search(term):
        return term in query
    pattern = rf"(?<!\w){re.escape(term)}(?!\w)"
    return re.search(pattern, query, flags=re.IGNORECASE) is not None


def _replace_term(query: str, term: str, synonym: str) -> str:
    """Replace one whole-term occurrence; CJK uses literal substring replacement."""
    if _CJK_CHAR.search(term):
        return re.sub(re.escape(term), synonym, query, count=1, flags=re.IGNORECASE)
    pattern = rf"(?<!\w){re.escape(term)}(?!\w)"
    return re.sub(pattern, synonym, query, count=1, flags=re.IGNORECASE)


def _plural(word: str) -> str | None:
    """The regular plural of a word, or ``None`` when it is no plain word, a gerund or already ends in s."""
    if not word.isascii() or not word.isalpha() or word.endswith(("s", "ing")):
        return None
    if word.endswith("y") and word[-2] not in "aeiou":
        return f"{word[:-1]}ies"
    if word.endswith(("x", "z", "ch", "sh")):
        return f"{word}es"
    return f"{word}s"


def _with_plurals(phrase: str) -> str:
    """The phrase followed by the plural of its words: the index has no stemming and servers write both numbers."""
    words = phrase.split()
    return " ".join([*words, *(plural for word in words if (plural := _plural(word)) is not None)])


def _primary_translations(chinese: Synonyms) -> dict[str, str]:
    """Each Chinese term of two or more characters mapped to its first synonym without a CJK character."""
    translations: dict[str, str] = {}
    for term, synonyms in chinese.items():
        primary = next((s for s in synonyms if not _CJK_CHAR.search(s)), None)
        if primary is not None and len(term) > 1:
            translations[term] = _with_plurals(primary)
    return translations


class SynonymExpander:
    """Synonym expansion for technical terms and concepts"""

    def __init__(self, config_path: str | Path | None = None) -> None:
        """Initialize synonym expander

        [INPUT]

        [POS]
        ``config/synonyms.yaml`` is the single source of truth for synonym mappings; a
        missing or unreadable file leaves the expander inert (ConfigLoader logs the reason).
        """
        config = ConfigLoader.load_synonyms(config_path)
        self._all_synonyms = {**config["english"], **config["chinese"], **config["generic"]}
        self._translations = _primary_translations(config["chinese"])
        self._translation_lengths = sorted({len(term) for term in self._translations}, reverse=True)
        logger.info(
            " Loaded %d synonym mappings (%d EN + %d ZH + %d generic)",
            len(self._all_synonyms),
            len(config["english"]),
            len(config["chinese"]),
            len(config["generic"]),
        )

    def bridge(self, query: str) -> str | None:
        """The query with every Chinese term of the lexicon replaced by its primary translation.

        [INPUT]

        [OUTPUT]
        The bridged query, or ``None`` when the query holds no Chinese term of the lexicon.

        [POS]
        Skill and tool names, and the descriptions of most servers, are English, so a request written in Chinese
        reaches them only through its translation. Replacing the terms one at a time (``expand``) leaves a variant
        with the rest of the request untranslated; this variant carries every translated term at once, so a
        server that holds several of them outscores a server that holds one. At each position the longest term wins.
        """
        if not self._translations or not _CJK_CHAR.search(query):
            return None
        parts: list[str] = []
        translated = False
        position = 0
        while position < len(query):
            for length in self._translation_lengths:
                chunk = query[position : position + length]
                primary = self._translations.get(chunk)
                if primary is not None:
                    parts.append(f" {primary} ")
                    position += len(chunk)
                    translated = True
                    break
            else:
                parts.append(query[position])
                position += 1
        return " ".join("".join(parts).split()) if translated else None

    def expand(self, query: str) -> list[str]:
        """Expand query with synonyms

        [INPUT]

        [OUTPUT]
        List of query variations including synonyms; the query itself first, the bridged query next.

        [POS]
        Generates multiple query variations: the bridged query, then one variation per synonym of each
        term the query holds. Limits to the first 5 variations to avoid explosion.
        """
        if not query.strip():
            return [query]

        expanded_queries = [query]

        bridged = self.bridge(query)
        if bridged is not None and bridged not in expanded_queries:
            expanded_queries.append(bridged)

        for term, synonyms in self._all_synonyms.items():
            if not _term_in_query(term, query):
                continue
            for synonym in synonyms:
                if synonym == term:
                    continue
                expanded_query = _replace_term(query, term, synonym)
                if expanded_query not in expanded_queries:
                    expanded_queries.append(expanded_query)

        return expanded_queries[:MAX_VARIANTS]
