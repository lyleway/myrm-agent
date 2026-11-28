"""Frontmatter alias resolution of the wiki's concept pages.

[INPUT]
- pathlib::Path (POS: standard library file path operations)
- utils.markdown_frontmatter::parse_frontmatter (POS: robust frontmatter YAML parser)

[OUTPUT]
- WikiAliasResolverMixin: alias to concept file lookup with a per-instance map and a process-wide, directory-mtime-guarded cache

[POS]
`WikiStructure` mixin; keeps the alias map out of the layout class. The host provides `concepts_dir`, `_alias_to_path_cache` and `list_concepts`.
"""

from collections.abc import Callable
from pathlib import Path
from typing import ClassVar


class WikiAliasResolverMixin:
    """Resolve a concept file by a frontmatter alias."""

    _vault_alias_shared_cache: ClassVar[dict[str, tuple[float, dict[str, Path]]]] = {}

    concepts_dir: Path
    _alias_to_path_cache: dict[str, Path] | None
    list_concepts: Callable[[], list[Path]]

    def resolve_alias_file_path(self, alias_name: str) -> Path | None:
        """Resolve a concept file path by frontmatter alias.

        Reads cached alias-to-path index, or builds it on demand by scanning concept articles.
        """
        if not alias_name:
            return None
        clean_key = alias_name.removesuffix(".md").strip().lower()
        if self._alias_to_path_cache is None:
            self._rebuild_alias_cache()
        if self._alias_to_path_cache:
            return self._alias_to_path_cache.get(clean_key)
        return None

    def invalidate_alias_cache(self) -> None:
        """Clear memory cache of frontmatter alias index."""
        self._alias_to_path_cache = None
        try:
            cache_key = str(self.concepts_dir.resolve())
            self._vault_alias_shared_cache.pop(cache_key, None)
        except Exception:
            pass

    def _rebuild_alias_cache(self) -> None:
        """Scan active concepts to build alias -> Path mapping, with mtime-guarded process cache."""
        dir_mtime = 0.0
        cache_key = ""
        try:
            if self.concepts_dir.is_dir():
                cache_key = str(self.concepts_dir.resolve())
                dir_mtime = self.concepts_dir.stat().st_mtime
                if cache_key in self._vault_alias_shared_cache:
                    cached_mtime, cached_mapping = self._vault_alias_shared_cache[cache_key]
                    if cached_mtime == dir_mtime:
                        self._alias_to_path_cache = cached_mapping.copy()
                        return
        except Exception:
            pass

        mapping: dict[str, Path] = {}
        for concept_path in self.list_concepts():
            try:
                with open(concept_path, encoding="utf-8", errors="ignore") as f:
                    chunk = f.read(2048)
                from myrm_agent_harness.utils.markdown_frontmatter import parse_frontmatter

                fm, _ = parse_frontmatter(chunk)
                aliases = fm.get("aliases")
                if isinstance(aliases, list):
                    for a in aliases:
                        if isinstance(a, str) and a.strip():
                            mapping[a.strip().lower()] = concept_path
                elif isinstance(aliases, str) and aliases.strip():
                    for a in aliases.split(","):
                        if a.strip():
                            mapping[a.strip().lower()] = concept_path
            except (OSError, UnicodeDecodeError):
                continue
        self._alias_to_path_cache = mapping
        if cache_key:
            self._vault_alias_shared_cache[cache_key] = (dir_mtime, mapping)
