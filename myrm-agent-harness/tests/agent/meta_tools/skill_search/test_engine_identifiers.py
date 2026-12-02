"""Identifier-aware search: snake_case and camelCase names, required terms, regex scope, tiny catalogs."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.meta_tools.skills.search.engine import (
    DEFAULT_BM25_MIN_RELEVANCE_SCORE,
    SkillSearchEngine,
    _build_skill_index_document,
    _split_identifier,
    _truncate_tool_desc,
)
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata


def _mcp(name: str, description: str, tools: dict[str, str]) -> SkillMetadata:
    return SkillMetadata(
        name=name,
        description=description,
        mcp=MCPSkillData(
            server=name,
            tools=list(tools),
            config=[],
            tool_schemas={tool: {"description": text, "inputSchema": {}} for tool, text in tools.items()},
        ),
    )


def _github() -> SkillMetadata:
    return _mcp(
        "mcp_github_skill",
        "GitHub repositories and code review",
        {
            "get_issue": "Get one issue by number",
            "listPullRequests": "List open pull requests of a repository.",
            "createIssue": "Open a new issue",
        },
    )


def _catalog() -> list[SkillMetadata]:
    """Six skills: enough for IDF to behave like a real catalog, with snake_case and camelCase tool names."""
    return [
        _github(),
        _mcp(
            "mcp_k8s_skill",
            "Kubernetes cluster operations",
            {"k8s_get_pods": "List pods", "k8s_scale": "Scale a deployment"},
        ),
        _mcp("mcp_auth_skill", "OAuth2 token management", {"oauth2_refresh": "Refresh an access token"}),
        SkillMetadata(name="pdf_skill", description="Read and fill PDF forms"),
        SkillMetadata(name="excel_skill", description="Spreadsheet formulas and charts"),
        SkillMetadata(name="calendar_skill", description="Schedule meetings and invites"),
    ]


def _names(results: list) -> list[str]:
    return [result.name for result in results]


class TestSplitIdentifier:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("get_issue", "get_issue get issue"),
            ("getIssue", "getIssue get Issue"),
            ("listPullRequests", "listPullRequests list Pull Requests"),
            ("XMLHttpRequest", "XMLHttpRequest XML Http Request"),
            ("k8s_get_pods", "k8s_get_pods k8s get pods"),
            ("tool_0", "tool_0 tool 0"),
            ("iPhone", "iPhone Phone"),
            ("_private", "_private private"),
            ("get_issue plain words", "get_issue get issue plain words"),
        ],
    )
    def test_keeps_the_identifier_and_appends_its_words(self, text: str, expected: str) -> None:
        assert _split_identifier(text) == expected

    @pytest.mark.parametrize("text", ["", "plain", "several plain words", "k8s", "OAuth2", "ISSUE", "a_b"])
    def test_text_without_inner_words_is_unchanged(self, text: str) -> None:
        assert _split_identifier(text) == text


class TestIdentifierQueries:
    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("getIssue", "mcp_github_skill"),
            ("get_issue", "mcp_github_skill"),
            ("pullRequests", "mcp_github_skill"),
            ("list_pull_requests", "mcp_github_skill"),
            ("createIssue", "mcp_github_skill"),
            ("k8s", "mcp_k8s_skill"),
            ("OAuth2", "mcp_auth_skill"),
            ("oauth2_refresh", "mcp_auth_skill"),
        ],
    )
    def test_names_and_their_words_reach_the_skill(self, query: str, expected: str) -> None:
        assert _names(SkillSearchEngine(_catalog()).search_bm25(query))[0] == expected

    def test_word_found_only_in_a_tool_description_reaches_the_skill(self) -> None:
        assert _names(SkillSearchEngine(_catalog()).search_bm25("deployment"))[0] == "mcp_k8s_skill"

    def test_index_document_keeps_names_as_typed(self) -> None:
        document = _build_skill_index_document(_github())
        assert "get_issue" in document
        assert "listPullRequests" in document
        assert "list Pull Requests" in document


class TestRequiredTerms:
    @pytest.mark.parametrize("query", ["+get_issue", "+get_issue repository", "+listPullRequests", "+createissue"])
    def test_required_tool_name_matches_the_indexed_name(self, query: str) -> None:
        assert _names(SkillSearchEngine(_catalog()).search_bm25(query)) == ["mcp_github_skill"]

    def test_required_name_missing_from_a_hit_filters_it_out(self) -> None:
        assert SkillSearchEngine(_catalog()).search_bm25("+get_issue pdf") == []


class TestRegexScope:
    @pytest.mark.parametrize(
        ("pattern", "expected"),
        [
            ("get_issue", "mcp_github_skill"),
            ("listPullRequests", "mcp_github_skill"),
            ("k8s_scale", "mcp_k8s_skill"),
            ("access token", "mcp_auth_skill"),
            ("^mcp_github_skill", "mcp_github_skill"),
            ("spreadsheet", "excel_skill"),
        ],
    )
    def test_pattern_scans_names_descriptions_and_tool_text(self, pattern: str, expected: str) -> None:
        assert _names(SkillSearchEngine(_catalog()).search_regex(pattern)) == [expected]

    def test_pattern_without_a_match_is_empty(self) -> None:
        assert SkillSearchEngine(_catalog()).search_regex("no_such_tool") == []


class TestSmallCatalog:
    @pytest.mark.parametrize("query", ["github", "issue", "repositories", "getIssue"])
    def test_single_skill_answers_a_single_word_query(self, query: str) -> None:
        assert _names(SkillSearchEngine([_github()]).search_bm25(query)) == ["mcp_github_skill"]

    def test_single_skill_still_ignores_a_query_it_does_not_carry(self) -> None:
        assert SkillSearchEngine([_github()]).search_bm25("kubernetes") == []

    def test_two_skills_answer_a_single_word_query_that_scores_below_the_configured_floor(self) -> None:
        # The long document scores 0.49 for the one term only it carries: under 0.5, above the floor of two skills.
        engine = SkillSearchEngine([_github(), SkillMetadata(name="pdf", description="forms")])
        assert _names(engine.search_bm25("repositories")) == ["mcp_github_skill"]

    def test_catalog_of_four_keeps_the_configured_floor(self) -> None:
        assert SkillSearchEngine(_catalog()[:4])._relevance_floor == DEFAULT_BM25_MIN_RELEVANCE_SCORE

    def test_floor_never_exceeds_the_configured_value(self) -> None:
        assert SkillSearchEngine(_catalog(), min_relevance_score=0.25)._relevance_floor == 0.25

    def test_large_catalog_still_drops_a_term_nearly_every_skill_carries(self) -> None:
        common = [SkillMetadata(name=f"skill_{index}", description="common workflow helper") for index in range(12)]
        engine = SkillSearchEngine([*common, SkillMetadata(name="pdf_skill", description="Read PDF forms")])
        assert engine.search_bm25("workflow") == []


class TestTruncateToolDescription:
    @pytest.mark.parametrize(
        ("description", "expected"),
        [
            ("Fetch data from api.github.com endpoints", "Fetch data from api.github.com endpoints"),
            ("Requires v1.2 or newer to list issues", "Requires v1.2 or newer to list issues"),
            ("e.g. list issues of a repository", "e.g. list issues of a repository"),
            ("Search for files (e.g. by name). Returns paths", "Search for files (e.g. by name)."),
            ("Get issue. Returns title and labels", "Get issue."),
            ("Search the web!  Returns links", "Search the web!"),
            ("Get issue.\nReturns title and labels", "Get issue."),
            ("获取议题。返回标题与标签", "获取议题。"),
            ("Ends with a dot.", "Ends with a dot."),
        ],
    )
    def test_cuts_at_the_first_sentence_end_only(self, description: str, expected: str) -> None:
        assert _truncate_tool_desc(description) == expected
