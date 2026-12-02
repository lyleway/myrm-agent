"""A line break or a code fence in a name is no reason to pass it (PTC repair roadmap D7).

POSIX allows LF, CR and backquotes in a directory name, so ``/ws/a\\nb/.git/config`` is a real file. The seven
protection predicates used to answer ``False`` for any text of that shape, which let a directory named that way take
every protected file below it out of the rules. They now refuse only text longer than a path can be and judge every
other text by its names; the boundaries that accept text as a path (`safe_join_path`, `coerce_filesystem_path`) still
refuse content-shaped text.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.path import (
    EVIDENCE_READONLY_PATTERNS,
    EXECUTABLE_GIT_METADATA_PATTERNS,
    MAX_PATH_LENGTH,
    PROTECTED_INSTRUCTION_PATTERNS,
    SENSITIVE_FILE_PATTERNS,
    coerce_filesystem_path,
    covers_dangerous_path,
    is_blocked_device_path,
    is_content_not_path,
    is_dangerous_path,
    is_evidence_readonly_file,
    is_executable_git_metadata_file,
    is_oversized_path,
    is_protected_instruction_file,
    is_sensitive_file,
    safe_join_path,
)
from myrm_agent_harness.core.security.path.pattern import compile_path_pattern, path_matches_pattern

Predicate = Callable[[str], bool]

_SHAPED_NAMES = ("a\nb", "a\rb", "a\r\nb", "a```b")


def _single_line_twin(text: str) -> str:
    """The same text with every line break and fence replaced by ordinary characters."""
    return text.replace("\r\n", "Q").replace("\n", "Q").replace("\r", "Q").replace("```", "QQQ")


# (predicate, a path template holding the shaped name as {d}, whether the path is protected)
_CASES: tuple[tuple[Predicate, str, bool], ...] = (
    (is_sensitive_file, "ws/{d}/.git/config", True),
    (is_sensitive_file, "ws/{d}/.env", True),
    (is_sensitive_file, "ws/{d}/id_rsa", True),
    (is_sensitive_file, "ws/{d}/notes.txt", False),
    (is_protected_instruction_file, "ws/{d}/AGENTS.md", True),
    (is_protected_instruction_file, "ws/{d}/.cursor/rules/style.mdc", True),
    (is_protected_instruction_file, "ws/{d}/README.md", False),
    (is_executable_git_metadata_file, "ws/{d}/.git/hooks/pre-commit", True),
    (is_executable_git_metadata_file, "ws/{d}/.git/config", True),
    (is_executable_git_metadata_file, "ws/{d}/src/main.py", False),
    (is_evidence_readonly_file, "{d}/evidence/raw.json", True),
    (is_evidence_readonly_file, "ws/{d}/user_inputs/brief.txt", True),
    (is_evidence_readonly_file, "ws/{d}/docs/brief.txt", False),
    (is_dangerous_path, "/etc/{d}", True),
    (is_dangerous_path, "/etc/{d}/passwd", True),
    (is_dangerous_path, "/tmp/{d}/ok.txt", False),
    (covers_dangerous_path, "/{d}/..", True),
    (covers_dangerous_path, "/tmp/{d}/ok.txt", False),
    (is_blocked_device_path, "/dev/{d}", True),
    (is_blocked_device_path, "/proc/{d}/mem", True),
    (is_blocked_device_path, "//./{d}", True),
    (is_blocked_device_path, "ws/{d}/notes.txt", False),
)


class TestShapedNamesAreJudgedByTheirNames:
    @pytest.mark.parametrize("name", _SHAPED_NAMES, ids=repr)
    @pytest.mark.parametrize(
        ("predicate", "template", "protected"), _CASES, ids=lambda case: getattr(case, "__name__", str(case)[:40])
    )
    def test_a_shaped_text_gets_the_verdict_of_its_single_line_twin(
        self, predicate: Predicate, template: str, protected: bool, name: str
    ) -> None:
        text = template.format(d=name)
        twin = _single_line_twin(text)

        assert predicate(twin) is protected, f"the single-line spelling {twin!r} is the control"
        assert predicate(text) is protected, f"{text!r} must be judged as {twin!r} is"

    @pytest.mark.parametrize(
        ("text", "predicate"),
        [
            ("//./NUL\n", is_blocked_device_path),
            ("/dev/x\ny", is_blocked_device_path),
            ("/etc/x\ny", is_dangerous_path),
            ("ws/a\n/.git/config", is_sensitive_file),
            ("ws/a\r/AGENTS.md", is_protected_instruction_file),
        ],
    )
    def test_the_spellings_that_slipped_through_are_caught(self, text: str, predicate: Predicate) -> None:
        assert predicate(text) is True


class TestOversizedTextIsStillRefused:
    PREDICATES = (
        is_sensitive_file,
        is_protected_instruction_file,
        is_executable_git_metadata_file,
        is_evidence_readonly_file,
        is_dangerous_path,
        covers_dangerous_path,
        is_blocked_device_path,
    )

    def test_the_bound_is_the_length_of_a_path(self) -> None:
        assert is_oversized_path("a" * MAX_PATH_LENGTH) is False
        assert is_oversized_path("a" * (MAX_PATH_LENGTH + 1)) is True
        assert is_oversized_path(None) is False
        assert is_oversized_path(b"a" * (MAX_PATH_LENGTH + 1)) is False

    @pytest.mark.parametrize("shape", ["{p}", "a\n{p}"])
    def test_a_text_longer_than_a_path_answers_false_as_before(self, shape: str) -> None:
        for sensitive in ("/etc/", "ws/.git/config/", "ws/AGENTS.md/", "evidence/", "/dev/"):
            text = shape.format(p=sensitive + "a" * MAX_PATH_LENGTH)
            assert [predicate(text) for predicate in self.PREDICATES] == [False] * len(self.PREDICATES), sensitive


class TestBoundariesStillRefuseContentShapedText:
    def test_content_not_path_keeps_its_three_shapes(self) -> None:
        assert is_content_not_path("a\nb") is True
        assert is_content_not_path("a\rb") is True
        assert is_content_not_path("a```b") is True
        assert is_content_not_path("a" * (MAX_PATH_LENGTH + 1)) is True
        assert is_content_not_path("a/b/c") is False

    def test_a_boundary_that_accepts_text_as_a_path_still_refuses_it(self, tmp_path: Path) -> None:
        for shaped in _SHAPED_NAMES:
            with pytest.raises(ValueError, match="content or multiline"):
                safe_join_path(str(tmp_path), shaped)
            assert coerce_filesystem_path(shaped) is None


def _built_in_pattern_sets() -> dict[str, tuple[str, ...]]:
    return {
        "sensitive": SENSITIVE_FILE_PATTERNS,
        "protected-instruction": PROTECTED_INSTRUCTION_PATTERNS,
        "evidence": EVIDENCE_READONLY_PATTERNS,
        "git-metadata": EXECUTABLE_GIT_METADATA_PATTERNS,
    }


def _path_a_pattern_covers(pattern: str, name: str) -> str:
    """A path the pattern covers, with the shaped *name* as the segment each ``**`` stands for."""
    segments = [name if segment == "**" else segment.replace("*", "q") for segment in pattern.split("/")]
    return "/".join(segments)


class TestPatternsThatEndInDoubleStar:
    """The trailing ``**`` compiles to ``.*``: without DOTALL a dot stops at the first line break."""

    TRAILING = sorted(
        {pattern for patterns in _built_in_pattern_sets().values() for pattern in patterns if pattern.endswith("**")}
    )

    def test_there_are_eleven_distinct_built_in_patterns_of_that_shape(self) -> None:
        assert len(self.TRAILING) == 11

    @pytest.mark.parametrize("pattern", TRAILING)
    @pytest.mark.parametrize("name", _SHAPED_NAMES, ids=repr)
    def test_a_covered_path_with_a_shaped_segment_is_matched(self, pattern: str, name: str) -> None:
        path = _path_a_pattern_covers(pattern, name)

        assert path_matches_pattern(path, pattern), f"{pattern} must cover {path!r}"
        assert path_matches_pattern(_single_line_twin(path), pattern)


class TestControlCharacterEquivalence:
    """Every built-in pattern treats a line break or a fence like any other character of a name."""

    SEGMENTS = (
        "a",
        "a\nb",
        "a\rb",
        "a```b",
        ".env",
        ".git",
        "config",
        "hooks",
        "evidence",
        "AGENTS.md",
        "k.pem",
        "rules",
        ".cursor",
    )

    def _paths(self) -> list[str]:
        paths: list[str] = []
        level = [""]
        for _ in range(3):
            level = [f"{prefix}/{segment}" if prefix else segment for prefix in level for segment in self.SEGMENTS]
            paths.extend(level)
        return paths

    def test_a_shaped_path_matches_exactly_when_its_single_line_twin_does(self) -> None:
        paths = self._paths()
        patterns = [pattern for patterns in _built_in_pattern_sets().values() for pattern in patterns]
        shaped = [path for path in paths if _single_line_twin(path) != path]
        assert len(patterns) >= 60 and len(shaped) > 1000

        differences = [
            (pattern, path)
            for pattern in patterns
            for path in shaped
            for case_sensitive in (True, False)
            if path_matches_pattern(path, pattern, case_sensitive=case_sensitive)
            != path_matches_pattern(_single_line_twin(path), pattern, case_sensitive=case_sensitive)
        ]

        assert differences == []

    def test_a_compiled_pattern_carries_dotall(self) -> None:
        assert compile_path_pattern("evidence/**").flags & re.DOTALL
