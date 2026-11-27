"""[INPUT]
- .base::WikiQueryBase (POS: 类型与共享状态)
- wiki.pipeline.cognitive_map.index_routing (POS: index-first 路由)
- wiki.retrieval.best_first (POS: best-first 图收敛)

[OUTPUT]
- WikiRetrievalMixin: 概念搜索、检索种子与索引命中

[POS]
`wiki/retrieval/query/` 的检索阶段；只负责找候选，不加载正文或生成答案。候选只来自 index.md、
侧车索引、页面索引与图扩展：不枚举库，也不为找候选而读页面，一次提问的代价只随命中数增长，不随库的大小增长。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from myrm_agent_harness.utils.logger_utils import get_agent_logger

from ...core.config import WikiQueryConfig
from ...pipeline.cognitive_map.index_routing import (
    IndexRouteEntry,
    match_index_entries,
    read_index_entries,
)
from ..best_first import RetrievalSeed, converge_retrieval_candidates
from .base import WikiQueryBase

logger = get_agent_logger(__name__)


@dataclass(frozen=True, slots=True)
class _ConceptSearchResult:
    article_paths: list[Path]
    index_matches: list[tuple[IndexRouteEntry, float]]
    seeds: list[RetrievalSeed]
    sidecar_directories: list[str]


def _directory_prefix(dir_path: str) -> str:
    """``dir/`` for a directory path; the vault root has no prefix, so every page lies under it."""
    directory = dir_path.strip("/")
    return f"{directory}/" if directory else ""


def _under(name: str, prefixes: tuple[str, ...]) -> bool:
    """Whether a page name lies under one of the directory prefixes; no prefixes means anywhere."""
    return not prefixes or name.startswith(prefixes)


class WikiRetrievalMixin(WikiQueryBase):
    """概念搜索、检索种子与索引命中。"""

    async def _search_concepts(
        self,
        query: str,
        query_config: WikiQueryConfig | None = None,
    ) -> _ConceptSearchResult:
        """Search for relevant concept articles via unified best-first convergence."""
        qc = query_config or self._query_config
        top_n = qc.max_context_articles
        index_matches = self._resolve_index_matches(query, qc)
        if index_matches:
            logger.info("wiki_index_route_hit=true seed_count=%d", len(index_matches))

        scope = self._routed_directory_prefixes(index_matches)
        seeds = await self._collect_retrieval_seeds(
            query,
            index_matches=index_matches,
            scope=scope,
            top_n=top_n,
            query_config=qc,
        )
        if not seeds:
            return _ConceptSearchResult([], index_matches, [], [])

        def converge(config: WikiQueryConfig) -> list[str]:
            return converge_retrieval_candidates(
                query=query,
                query_config=config,
                structure=self._structure,
                indexer=self._indexer,
                seeds=seeds,
                max_results=top_n,
                scope=scope,
            )

        expanded = converge(qc)
        if not expanded and qc.query_mode == "raw_claim":
            expanded = converge(replace(qc, query_mode="auto"))

        resolved: list[Path] = []
        seen_paths: set[Path] = set()
        for name in expanded:
            path = self._structure.resolve_concept_file_path(name)
            if path and path not in seen_paths:
                seen_paths.add(path)
                resolved.append(path)
        sidecar_directories = self._sidecar_directories_from_articles(resolved)
        return _ConceptSearchResult(resolved[:top_n], index_matches, seeds, sidecar_directories)

    async def _collect_retrieval_seeds(
        self,
        query: str,
        *,
        index_matches: list[tuple[IndexRouteEntry, float]],
        scope: tuple[str, ...],
        top_n: int,
        query_config: WikiQueryConfig,
    ) -> list[RetrievalSeed]:
        seeds: list[RetrievalSeed] = []
        seen: set[str] = set()

        def add_seed(name: str, score: float, source: str) -> None:
            normalized = self._normalize_concept_name(name)
            if not normalized or normalized in seen:
                return
            seen.add(normalized)
            seeds.append(RetrievalSeed(normalized, score, source))

        for entry, score in index_matches:
            add_seed(entry.link_name, score, "index")

        page_hits = await self._search_page_index(query, top_n)

        if query_config.sidecar_retrieval_enabled:
            sidecar_names = await self._sidecar_seed_names(
                query,
                [*(seed.concept_name for seed in seeds), *(name for name, _score in page_hits)],
                scope=scope,
                top_n=top_n,
                query_config=query_config,
            )
            for index, name in enumerate(sidecar_names):
                add_seed(name, max(0.4, 1.0 - index * 0.05), "sidecar")

        if self._config.enable_semantic_search and self._search_fn is not None:
            try:
                results = await self._search_fn(query, top_n)
                for path, score in results[:top_n]:
                    add_seed(self._concept_name_from_path(path), float(score), "fts")
            except Exception as e:
                logger.warning(f"Injected search_fn failed: {e}")

        for concept_name, score in page_hits:
            add_seed(concept_name, float(score), "fts")
            if len(seeds) >= top_n * 3:
                break

        return seeds

    async def _search_page_index(self, query: str, top_n: int) -> list[tuple[str, float]]:
        """The indexed pages that best match the question, none when the index search fails."""
        try:
            return await self._indexer.search(query, limit=max(top_n * 6, 20))
        except Exception as e:
            logger.warning(f"FTS5 semantic search failed: {e}")
            return []

    def _resolve_index_matches(
        self,
        query: str,
        query_config: WikiQueryConfig | None = None,
    ) -> list[tuple[IndexRouteEntry, float]]:
        qc = query_config or self._query_config
        if not qc.index_first_enabled:
            return []
        entries = read_index_entries(self._structure)
        if not entries:
            return []
        return match_index_entries(
            query,
            entries,
            max_hits=max(1, qc.max_index_hits),
            min_score=qc.index_min_match_score,
        )

    def _routed_directory_prefixes(self, index_matches: list[tuple[IndexRouteEntry, float]]) -> tuple[str, ...]:
        """Directory prefixes (``dir/``) of the existing pages the index routed the question to.

        The search stays inside them; a routed page at the top of the vault names no directory, so it narrows
        nothing, and a page the index lists but the vault no longer has routes nowhere.
        """
        prefixes: dict[str, None] = {}
        for entry, _score in index_matches:
            path = self._structure.resolve_concept_file_path(entry.link_name)
            if path is None:
                continue
            directory = self._concept_name_from_path(path).rpartition("/")[0]
            if directory:
                prefixes[f"{directory}/"] = None
        return tuple(prefixes)

    async def _sidecar_seed_names(
        self,
        query: str,
        candidates: list[str],
        *,
        scope: tuple[str, ...],
        top_n: int,
        query_config: WikiQueryConfig,
    ) -> list[str]:
        """Pages among ``candidates`` that sit in a directory whose L0/L1 summary matches the question.

        A sidecar names a directory, and no page is listed or read to find that directory's pages: they are the
        candidates the index routing and the page index already found, kept in candidate order.
        """
        max_dirs = max(0, query_config.max_sidecar_directories)
        if max_dirs == 0:
            return []
        try:
            sidecar_hits = await self._indexer.search_sidecars(query, limit=max(top_n * 3, 8))
        except Exception as e:
            logger.warning("Sidecar retrieval failed: %s", e)
            return []

        directories = tuple(dict.fromkeys(_directory_prefix(dir_path) for dir_path, _level, _score in sidecar_hits))
        directories = directories[:max_dirs]
        if not directories:
            return []
        names = [name for name in dict.fromkeys(candidates) if _under(name, scope) and _under(name, directories)]
        return names[:top_n]

    def _sidecar_directories_from_articles(self, article_paths: list[Path]) -> list[str]:
        ordered_dirs: list[str] = []
        seen_dirs: set[str] = set()
        for article in article_paths:
            try:
                rel = article.relative_to(self._structure.concepts_dir).with_suffix("")
            except ValueError:
                continue
            dir_path = "" if str(rel.parent) in (".", "") else str(rel.parent).replace("\\", "/")
            if not dir_path or dir_path in seen_dirs:
                continue
            seen_dirs.add(dir_path)
            ordered_dirs.append(dir_path)
        return ordered_dirs
