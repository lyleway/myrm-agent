"""Skill search engine: BM25 and regex search over the skills an agent can invoke.

[INPUT]
- toolkits.retriever.bm25_retrieval::BM25Retriever (POS: In-memory BM25 inverted index over document chunks, ranked by keyword score)
- agent.meta_tools.skills.search.query_expansion::QueryExpander (POS: Adds recall for queries written without the "concept/translation/synonym" format)
- agent.meta_tools.skills.search.types::SKILL_SEARCH_TOP_K, SkillSearchResult (POS: The result window and result entry of a skill search)
- backends.skills.types::SkillMetadata (POS: Skill metadata definition)

[OUTPUT]
- SkillSearchEngine: builds its index once and answers BM25, regex, ``select:name`` and ``+term`` queries
- DEFAULT_BM25_MIN_RELEVANCE_SCORE: the relevance floor a BM25 hit must reach in a catalog of four or more skills

[POS]
The lexical search behind ``skill_search_tool``. A skill is one index document: its name, its description and, for an
MCP skill, every tool name with the first sentence of the tool description. Names are indexed as typed plus the words
inside them, so a model reaches a tool by its exact name or by its words; regex search reads the same document. The
caller writes multilingual queries as "concept/translation/synonym" and jieba segments the CJK parts. The query "*"
lists every skill as the fallback.
"""

from __future__ import annotations

import logging
import math
import re
import time
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.retriever.bm25_retrieval import BM25Retriever

from .query_expansion import QueryExpander
from .types import SKILL_SEARCH_TOP_K, SkillSearchResult

if TYPE_CHECKING:
    from myrm_agent_harness.backends.skills.types import SkillMetadata

logger = logging.getLogger(__name__)

DEFAULT_BM25_MIN_RELEVANCE_SCORE = 0.5
MCP_TOOL_SHORT_DESC_MAX_CHARS = 80

# lower-or-digit followed by upper ("getIssue"), and the end of an acronym of two or more capitals ("XMLHttp" ->
# "XML" "Http"; "OAuth2" stays whole).
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z]{2})(?=[A-Z][a-z])")
# CJK sentence punctuation, or . ! ? that a new sentence follows (the text is whitespace-normalized first).
# "api.github.com", "v1.2" and "e.g. by name" go on.
_SENTENCE_END = re.compile(r"[。！？]|[.!?](?= (?![a-z])|$)")


def _split_identifier(text: str) -> str:
    """Spell out the words inside ``snake_case`` and ``camelCase`` identifiers, keeping each identifier as typed.

    ``get_issue`` and ``getIssue`` both gain ``get issue`` after themselves, so a caller reaches a tool by its exact
    name (``+get_issue`` included) or by its words. The skill and tool names of the index and the query share this
    one rule; case, hyphens, versions and URLs reach the tokenizer untouched. A lone letter ("i" of ``iPhone``) is no
    word; a lone digit ("0" of ``tool_0``) is.
    """
    words: list[str] = []
    for token in text.split():
        words.append(token)
        parts = [
            part
            for piece in token.split("_")
            for part in _CAMEL_BOUNDARY.split(piece)
            if len(part) > 1 or part.isdigit()
        ]
        if parts != [token]:
            words.extend(parts)
    return " ".join(words)


def _small_catalog_floor(catalog_size: int) -> float:
    """The relevance floor a catalog of *catalog_size* skills can still satisfy.

    BM25 weighs a term by how few skills carry it (``ln(1 + (N - n + 0.5) / (n + 0.5))``), so in a catalog of one or two
    skills even a term that only one skill carries scores below the configured floor, and the floor would answer
    every query with nothing. Half the weight of such a term keeps its match above the floor and leaves a catalog of
    four or more skills at the configured value.
    """
    return math.log1p((catalog_size - 0.5) / 1.5) / 2


def _truncate_tool_desc(description: str, max_chars: int = MCP_TOOL_SHORT_DESC_MAX_CHARS) -> str:
    """The first sentence of a tool description when it fits *max_chars*, else the text clipped at a word."""
    text = " ".join((description or "").split())
    if not text:
        return ""
    match = _SENTENCE_END.search(text)
    if match and match.end() <= max_chars:
        return text[: match.end()]
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars].rsplit(" ", 1)[0] if " " in text[:max_chars] else text[:max_chars]
    return clipped.rstrip(",;: ") + "…"


def _build_skill_index_document(skill: SkillMetadata) -> str:
    """Build BM25 index text for a skill; enrich MCP skills with tool-level tokens."""
    base = f"{_split_identifier(skill.name)} {skill.description}"
    if not skill.mcp or not skill.mcp.tools:
        return base
    tool_schemas = skill.mcp.tool_schemas or {}
    tool_parts: list[str] = []
    for tool_name in skill.mcp.tools:
        token = _split_identifier(tool_name)
        schema_entry = tool_schemas.get(tool_name)
        if not isinstance(schema_entry, dict):
            tool_parts.append(token)
            continue
        desc_raw = schema_entry.get("description")
        desc = _truncate_tool_desc(str(desc_raw)) if isinstance(desc_raw, str) else ""
        tool_parts.append(f"{token} {desc}".strip() if desc else token)
    if not tool_parts:
        return base
    return f"{base} {' '.join(tool_parts)}"


class SkillSearchEngine:
    """技能搜索引擎

    在 agent 初始化时构建 BM25 索引, 支持:
    - BM25 自然语言搜索(中英文, 复用 jieba 分词)
    - Regex 模式匹配搜索
    """

    def __init__(
        self,
        skills: list[SkillMetadata],
        min_relevance_score: float = DEFAULT_BM25_MIN_RELEVANCE_SCORE,
        enable_query_expansion: bool = True,
    ) -> None:
        """初始化BM25搜索引擎

        Args:
            skills: 技能列表
            min_relevance_score: BM25 最低相关性阈值（anti-noise）。仅返回 score >= 阈值的命中，
                强相关命中典型区间 [0, 10]；只有一两个技能的目录里任何词的权重都偏低，
                阈值随目录规模下调（见 _small_catalog_floor）。
            enable_query_expansion: 是否启用查询扩展（同义词、拼写纠正）
        """
        self._skills = list(skills)
        self._min_relevance_score = min_relevance_score
        self._relevance_floor = min(min_relevance_score, _small_catalog_floor(len(self._skills)))
        self._enable_expansion = enable_query_expansion
        self._expander = QueryExpander() if enable_query_expansion else None
        self._documents = [_build_skill_index_document(s) for s in self._skills]
        self._retriever = BM25Retriever(self._documents)
        logger.info(
            " SkillSearchEngine 已构建(%d 个技能已索引) | BM25阈值: %.2f | 查询扩展: %s",
            len(self._skills),
            self._relevance_floor,
            "enabled" if enable_query_expansion else "disabled",
        )

    def search_bm25(self, query: str, top_k: int = SKILL_SEARCH_TOP_K) -> list[SkillSearchResult]:
        """BM25 自然语言搜索

        特殊查询:
        - "*" 或 "all" 返回所有技能(用于浏览全部)

        [POS]
        Supports query expansion for handling synonyms and typos when enabled.
        """
        if not query.strip():
            return []

        raw_query = query.strip()
        if raw_query in ["*", "all"]:
            logger.info(
                " [SkillSearch] 特殊查询 '%s' -> 返回全部 %d 个技能",
                query,
                len(self._skills),
            )
            return [SkillSearchResult(name=s.name, description=s.description, score=1.0) for s in self._skills]

        if raw_query.lower().startswith("select:"):
            return self._select_exact(raw_query[len("select:") :])

        required_terms, query = self._split_required_terms(raw_query)
        if not query:
            return self._filter_required_terms(
                [SkillSearchResult(name=s.name, description=s.description, score=1.0) for s in self._skills],
                required_terms,
            )[:top_k]

        start_time = time.perf_counter()
        query = _split_identifier(query)

        # Query expansion if enabled
        if self._enable_expansion and self._expander:
            expanded_queries = self._expander.expand(query)
            if len(expanded_queries) > 1:
                logger.info(
                    " [QueryExpansion] '%s' -> %d variations",
                    query,
                    len(expanded_queries),
                )
        else:
            expanded_queries = [query]

        # Required-term queries must consider the whole corpus; top-k truncation
        # before filtering can drop the only matching skill.
        candidate_limit = len(self._skills) if required_terms else top_k * 2
        all_results: dict[int, float] = {}  # idx -> max_score
        for expanded_query in expanded_queries:
            raw_results = self._retriever.search(expanded_query, top_k=candidate_limit, only_relevant=False)
            for idx, score in raw_results:
                if score >= self._relevance_floor:
                    all_results[idx] = max(all_results.get(idx, 0.0), score)

        # Sort by score (desc) and skill name (asc) for stable tie-break
        sorted_results = sorted(all_results.items(), key=lambda x: (-x[1], self._skills[x[0]].name))
        results = [
            SkillSearchResult(
                name=self._skills[idx].name,
                description=self._skills[idx].description,
                score=score,
            )
            for idx, score in sorted_results
        ]
        results = self._filter_required_terms(results, required_terms)[:top_k]

        elapsed_ms = (time.perf_counter() - start_time) * 1000

        # Observability: Log search outcome
        if results:
            logger.info(
                " [BM25Search] 查询 '%s' | 结果数: %d | Top-1: %s (分数: %.2f) | 耗时: %.2fms",
                query,
                len(results),
                results[0].name,
                results[0].score,
                elapsed_ms,
            )
        else:
            logger.warning(
                " [BM25Search] 查询 '%s' | 无结果 (所有分数 < %.2f) | 耗时: %.2fms",
                query,
                self._relevance_floor,
                elapsed_ms,
            )

        return results

    def _select_exact(self, names: str) -> list[SkillSearchResult]:
        """Return exact skill metadata for ``select:name1,name2``."""
        wanted = {name.strip() for name in names.split(",") if name.strip()}
        if not wanted:
            return []
        return [
            SkillSearchResult(name=skill.name, description=skill.description, score=1.0)
            for skill in self._skills
            if skill.name in wanted
        ]

    @staticmethod
    def _split_required_terms(query: str) -> tuple[list[str], str]:
        """Parse ``+term`` tokens while leaving the natural-language remainder."""
        required: list[str] = []
        remaining: list[str] = []
        for token in query.split():
            if token.startswith("+") and len(token) > 1:
                required.append(token[1:].lower())
            else:
                remaining.append(token)
        return required, " ".join(remaining)

    def _filter_required_terms(
        self,
        results: list[SkillSearchResult],
        required_terms: list[str],
    ) -> list[SkillSearchResult]:
        """Keep only results whose indexed document contains every required term."""
        if not required_terms:
            return results
        by_name = {skill.name: self._documents[idx].lower() for idx, skill in enumerate(self._skills)}
        return [result for result in results if all(term in by_name.get(result.name, "") for term in required_terms)]

    def search_regex(self, pattern: str, top_k: int = SKILL_SEARCH_TOP_K) -> list[SkillSearchResult]:
        """Regex 模式匹配搜索

        匹配对象是 BM25 使用的同一份索引文档: 技能名、描述, 以及 MCP 技能的工具名与工具首句描述.

        特殊模式:
        - ".*" 或 "^.*$" 返回所有技能(用于浏览全部)
        """
        if not pattern.strip():
            return []

        if pattern.strip() in [".*", "^.*$", ".+", "^.+$"]:
            logger.info(
                " [SkillSearch] 特殊模式 '%s' -> 返回全部 %d 个技能",
                pattern,
                len(self._skills),
            )
            return [SkillSearchResult(name=s.name, description=s.description, score=1.0) for s in self._skills[:top_k]]

        start_time = time.perf_counter()
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            logger.warning("Invalid regex pattern %r: %s", pattern, e)
            return []

        results: list[SkillSearchResult] = []
        for skill, document in zip(self._skills, self._documents, strict=True):
            if regex.search(document):
                results.append(SkillSearchResult(name=skill.name, description=skill.description, score=1.0))
                if len(results) >= top_k:
                    break

        elapsed_ms = (time.perf_counter() - start_time) * 1000
        logger.info(
            " [RegexSearch] 模式 '%s' | 结果数: %d | 耗时: %.2fms",
            pattern,
            len(results),
            elapsed_ms,
        )

        return results
