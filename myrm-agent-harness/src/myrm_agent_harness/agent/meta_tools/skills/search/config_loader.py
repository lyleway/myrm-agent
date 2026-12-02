"""Configuration Loader

Loads the synonym, generic-word and typo correction sections of the search vocabulary
(``config/synonyms.yaml``) into one typed ``SearchConfig``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TypedDict

import yaml

logger = logging.getLogger(__name__)

type Synonyms = dict[str, list[str]]


class SearchConfig(TypedDict):
    """The sections of ``config/synonyms.yaml``."""

    english: Synonyms
    chinese: Synonyms
    generic: Synonyms
    typos: dict[str, str]


def _safe_loader() -> type[yaml.SafeLoader | yaml.CSafeLoader]:
    """The libyaml parser when this PyYAML build has it, else the pure Python one; both build plain data only.

    Every search engine reads the vocabulary twice (typos, synonyms): 3 ms with libyaml, 28 ms without.
    """
    return getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _empty_config() -> SearchConfig:
    return {"english": {}, "chinese": {}, "generic": {}, "typos": {}}


def _synonym_section(name: str, raw: object) -> Synonyms:
    """The entries of a synonym section that map a text to a list of texts; the others are logged and left out."""
    if not isinstance(raw, dict):
        if raw is not None:
            logger.warning("Search config section %r is not a mapping, ignoring it", name)
        return {}
    section: Synonyms = {}
    for term, synonyms in raw.items():
        if isinstance(term, str) and isinstance(synonyms, list) and all(isinstance(s, str) for s in synonyms):
            section[term] = synonyms
        else:
            logger.warning("Search config entry %r in section %r is not a list of texts, ignoring it", term, name)
    return section


def _typo_section(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        if raw is not None:
            logger.warning("Search config section 'typos' is not a mapping, ignoring it")
        return {}
    section: dict[str, str] = {}
    for typo, fix in raw.items():
        if isinstance(typo, str) and isinstance(fix, str):
            section[typo] = fix
        else:
            logger.warning("Search config typo %r is not text, ignoring it", typo)
    return section


class ConfigLoader:
    """Loads search configuration from YAML files"""

    @staticmethod
    def load_synonyms(config_path: str | Path | None = None) -> SearchConfig:
        """Load synonym mappings from YAML

        [INPUT]

        [OUTPUT]
        The 'english', 'chinese', 'generic' and 'typos' sections; an entry that is not text is left out.

        [POS]
        Loads external configuration for flexible synonym management.
        Falls back to empty dicts if file not found.
        """
        if config_path is None:
            config_path = Path(__file__).parent / "config" / "synonyms.yaml"
        else:
            config_path = Path(config_path)

        if not config_path.exists():
            logger.warning("Synonym config not found at %s, using empty mappings", config_path)
            return _empty_config()

        try:
            with open(config_path, encoding="utf-8") as f:
                raw = yaml.load(f, Loader=_safe_loader())  # noqa: S506 - both loaders are the safe ones
        except (OSError, ValueError, yaml.YAMLError) as e:
            logger.error("Failed to load synonym config from %s: %s", config_path, e)
            return _empty_config()

        if not isinstance(raw, dict):
            logger.warning("Synonym config at %s has unexpected format, using empty mappings", config_path)
            return _empty_config()

        return {
            "english": _synonym_section("english", raw.get("english")),
            "chinese": _synonym_section("chinese", raw.get("chinese")),
            "generic": _synonym_section("generic", raw.get("generic")),
            "typos": _typo_section(raw.get("typos")),
        }
