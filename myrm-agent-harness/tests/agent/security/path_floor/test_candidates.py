"""Which strings of a tool call the floor reads as paths (PTC repair roadmap G1, candidate rules).

The values under a path key are paths by their key. Any other string is a candidate only when it looks like one, so
prose and ids cost nothing; the shapes that are kept and the ones that are dropped are listed here, each with its reason.
"""

from __future__ import annotations

import re

import pytest

from myrm_agent_harness.agent.security.path_floor.candidates import (
    MAX_LEAVES,
    MCP_EXTRA_PATH_KEYS,
    TooManyLeavesError,
    candidate_texts,
)
from myrm_agent_harness.agent.security.path_floor.file_url import FileUrlRefusal, NormalizedText
from myrm_agent_harness.agent.security.path_floor.literals import PROTECTED_LITERAL_SEGMENTS, has_protected_literal
from myrm_agent_harness.agent.security.path_security import (
    EXECUTABLE_GIT_METADATA_PATTERNS,
    PROTECTED_INSTRUCTION_PATTERNS,
)


def _texts(params: dict[str, object]) -> list[str]:
    return [read.text for read in candidate_texts(params) if isinstance(read, NormalizedText)]


class TestUnkeyedStrings:
    @pytest.mark.parametrize(
        "text",
        [
            "/etc/passwd",
            "~/.ssh/id_rsa",
            "~",
            "\\\\server\\share",
            "C:\\Users\\me\\a.txt",
            "C:/Users/me/a.txt",
            "../outside.txt",
            "d/../x",
            "d/../x y",
            "docs/AGENTS.md",
            "agents.md",
            ".git/hooks/pre-commit",
            "sub/.git/config",
            "https://example.com/org/repo/blob/main/AGENTS.md",
            "x" * 5 + "/.cursor/rules/a.mdc",
        ],
    )
    def test_a_string_that_starts_like_a_path_or_holds_a_protected_name_is_a_candidate(self, text: str) -> None:
        assert _texts({"note": text}) == [text.strip()]

    @pytest.mark.parametrize(
        "text",
        [
            "hello world",
            "Update docs/AGENTS.md",  # whitespace and no anchor: prose; the residual is registered, not hidden
            "my docs/AGENTS.md",
            "see x/y for details",
            "550e8400-e29b-41d4-a716-446655440000",
            "a1b2c3",
            "pipe",
            "s.sock",
            "reports/q1.csv",
            "docs/readme.md",
            "",
            "   ",
            "first line\n/etc/passwd",
            "```\n/etc/passwd\n```",
            "text with ```fence``` and /etc/passwd",
        ],
    )
    def test_prose_ids_content_and_bare_words_are_not(self, text: str) -> None:
        assert _texts({"note": text}) == []

    def test_a_file_url_is_a_candidate_read_as_the_path_it_names(self) -> None:
        assert _texts({"note": "file:///etc/passwd"}) == ["/etc/passwd"]
        assert [read for read in candidate_texts({"note": "file:///x%2fy"}) if isinstance(read, FileUrlRefusal)]

    def test_prose_about_a_url_is_prose(self) -> None:
        assert _texts({"note": "see file:///etc/passwd for details"}) == []
        assert _texts({"note": "file: README"}) == []


class TestKeyedValues:
    @pytest.mark.parametrize(
        "key", ["path", "file_path", "filepath", "target", "source_file", "destination", "output_path"]
    )
    def test_a_value_under_a_path_key_is_judged_whatever_it_looks_like(self, key: str) -> None:
        assert _texts({key: "plain.txt"}) == ["plain.txt"]
        assert _texts({key: "two words.txt"}) == ["two words.txt"]

    def test_the_mcp_keys_beyond_the_shared_set_are_extra_keys_only_here(self) -> None:
        assert set(MCP_EXTRA_PATH_KEYS) == {"destination", "output_path"}

    def test_each_text_is_judged_once_whichever_way_it_is_found(self) -> None:
        assert _texts({"path": "/etc/passwd", "note": "/etc/passwd", "list": ["/etc/passwd", " /etc/passwd "]}) == [
            "/etc/passwd"
        ]

    def test_a_whitespace_only_value_is_no_candidate(self) -> None:
        assert _texts({"path": "   "}) == []


class TestWalk:
    def test_strings_are_found_at_any_depth_in_objects_and_lists(self) -> None:
        params: dict[str, object] = {"a": {"b": [{"c": ["/deep/one"]}], "d": "/two"}, "e": ["/three", 4, None, True]}
        assert set(_texts(params)) == {"/deep/one", "/two", "/three"}

    def test_the_keys_of_nested_objects_are_read_like_values(self) -> None:
        assert _texts({"data": {"AGENTS.md": "content", "/etc/hosts": "x"}}) == ["AGENTS.md", "/etc/hosts"]

    def test_the_top_level_parameter_names_are_not_read(self) -> None:
        assert _texts({"AGENTS.md": 1, "/etc/passwd": 2}) == []

    def test_a_deeply_nested_value_cannot_exhaust_the_interpreter_stack(self) -> None:
        node: object = "/etc/passwd"
        for _ in range(50_000):
            node = [node]
        assert _texts({"deep": node}) == ["/etc/passwd"]

    def test_a_call_past_the_leaf_limit_is_refused_as_a_whole(self) -> None:
        with pytest.raises(TooManyLeavesError):
            list(candidate_texts({"many": ["x"] * (MAX_LEAVES + 1)}))
        assert list(candidate_texts({"many": ["x"] * MAX_LEAVES})) == []

    def test_every_leaf_counts_towards_the_limit_keys_included(self) -> None:
        half = {str(index): "x" for index in range(MAX_LEAVES // 2 + 1)}
        with pytest.raises(TooManyLeavesError):
            list(candidate_texts({"data": half}))


class TestProtectedNames:
    """The candidate rule and the fold read the names the 27 protected patterns are made of."""

    def test_every_protected_pattern_is_made_of_literal_segments_and_double_stars_only(self) -> None:
        patterns = (*PROTECTED_INSTRUCTION_PATTERNS, *EXECUTABLE_GIT_METADATA_PATTERNS)
        assert len(patterns) == 27
        for pattern in patterns:
            for segment in pattern.split("/"):
                assert segment == "**" or re.fullmatch(r"[^*?\[\]{}]+", segment), pattern

    def test_the_names_are_derived_from_the_patterns_not_copied(self) -> None:
        assert set(PROTECTED_LITERAL_SEGMENTS) == {
            "AGENTS.md",
            "CLAUDE.md",
            "SOUL.md",
            "USER.md",
            ".user.md",
            "MEMORY.md",
            ".myrm.md",
            "myrm.md",
            ".hermes.md",
            "HERMES.md",
            ".cursorrules",
            ".clinerules",
            ".windsurfrules",
            ".cursor",
            "rules",
            ".myrm",
            ".claude",
            ".github",
            "copilot-instructions.md",
            ".git",
            "config",
            "hooks",
            "modules",
        }

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("AGENTS.md", True),
            ("agents.md", True),
            ("a/AGENTS.md/b", True),
            ("a\\AGENTS.md", True),
            ("AGENTS.md.bak", False),
            ("xAGENTS.md", False),
            ("repo:CLAUDE.md", False),
            ("docs/AGENTS.md.bak", False),
            (".github/workflows/x.yml", True),
        ],
    )
    def test_a_name_counts_only_as_a_whole_segment_in_any_case(self, text: str, expected: bool) -> None:
        assert has_protected_literal(text) is expected
