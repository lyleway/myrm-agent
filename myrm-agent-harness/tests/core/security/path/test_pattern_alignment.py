"""One ``fullmatch`` decides what retrying on every suffix decided.

``path_matches_pattern`` matches a relative pattern at every segment boundary with a single ``fullmatch`` against a
pattern that starts with a lead-in over the leading segments (``pattern._compile_aligned``). The oracle below is the
retry formulation: ``fullmatch`` on the whole path, then on every suffix that follows a ``/``. The two must give the
same answer for every pair, exceptions included: a different answer is a protected file left reachable or a
harmless one refused. The matcher also has to stay cheap on the long paths a model can type.
"""

from __future__ import annotations

import functools
import itertools
import re
import time
from collections.abc import Callable, Iterable, Iterator

import pytest

from myrm_agent_harness.core.security.path import rules
from myrm_agent_harness.core.security.path.pattern import (
    _ANY_DEPTH_LEAD_IN,
    _RECURSIVE_DIR,
    _compile_aligned,
    compile_path_pattern,
    normalise_path_pattern,
    path_matches_pattern,
)

Outcome = bool | type[re.error]

BUILT_IN_PATTERNS: tuple[str, ...] = tuple(
    dict.fromkeys(
        [
            *rules.SENSITIVE_FILE_PATTERNS,
            *rules.PROTECTED_INSTRUCTION_PATTERNS,
            *rules.EXECUTABLE_GIT_METADATA_PATTERNS,
            *rules.EVIDENCE_READONLY_PATTERNS,
        ]
    )
)
PROTECTED_PATTERNS: tuple[str, ...] = (
    *rules.PROTECTED_INSTRUCTION_PATTERNS,
    *rules.EXECUTABLE_GIT_METADATA_PATTERNS,
)
SYNTHETIC_PATTERNS: tuple[str, ...] = (
    "*",
    "**",
    "**/*",
    "**/**",
    "*.py",
    "**/*.py",
    "src/**/*.py",
    "a/**/b",
    "a/**/**/b",
    "**/a/**/b/**/c",
    "?",
    "a?c",
    "[ab]*",
    "[!ab]/x",
    "x/*/y",
    "x/**",
    "/etc/**",
    "/etc/*",
    "/abs/only",
    ".env",
    "**/.env*",
    "docs/*.md",
    "a\\b",
    "**/node_modules/**",
    "dir/",
)
ALL_PATTERNS: tuple[str, ...] = (*BUILT_IN_PATTERNS, *SYNTHETIC_PATTERNS)
UNUSABLE_PATTERNS: tuple[str, ...] = ("", "   ", "[", "[bad", "a/[bad", "**/[x")

ADVERSARIAL_PATHS: tuple[str, ...] = (
    # Runs of separators: an empty segment is a boundary like any other.
    "/",
    "//",
    "///",
    "a/",
    "/a",
    "/a/",
    "a//b",
    "a///b",
    "//a//b",
    "///a///b///",
    # Windows separators and drive or share prefixes.
    "\\",
    "\\\\",
    "a\\b",
    "a\\\\b",
    "\\\\server\\share\\x.csv",
    "C:\\Users\\u\\.ssh\\id_rsa",
    # Dot segments are ordinary text to the matcher.
    ".",
    "..",
    "../..",
    "a/../b",
    "./a/./b",
    # Control characters inside and between segments: ``.`` does not span a newline, ``[^/]`` does.
    "a\nb",
    "a\nb/c",
    "a/b\nc",
    "\n",
    "/\n",
    "a/\n/b",
    "\r/x",
    "a\0b/c",
    "evidence/a\nb.txt",
    # Non-ASCII and mixed case.
    "é/ü.txt",
    "ÉCOLE/.ENV",
    ".ENV",
    "a/.Env",
    "AGENTS.md",
    "docs/Agents.MD",
    # Real-looking protected locations at several depths.
    ".env",
    "x/y/.env.local",
    ".git/config",
    ".git/hooks/pre-commit",
    "sub/.git/hooks/pre-commit",
    "a/.git/modules/m/hooks/post-merge",
    ".cursor/rules",
    ".cursor/rules/x.mdc",
    "evidence",
    "src/main.py",
    "a/b/c/d/src/app/main.py",
    # Deep paths.
    "a/" * 64 + "x.txt",
    "a/" * 8 + "src/main.py",
    ".git/modules/" * 8 + "a/zz",
)

PREFIXES: tuple[str, ...] = ("", "/", "ws/", "/home/u/ws/")
SPELLINGS: tuple[Callable[[str], str], ...] = (
    lambda text: text,
    lambda text: text.upper(),
    lambda text: text.replace("/", "\\"),
    lambda text: text.replace("/", "//"),
    lambda text: text + "/",
)


def _retry_matches(path: str, pattern: str, *, case_sensitive: bool) -> bool:
    """The retry formulation: the whole path first, then every suffix after a ``/``."""
    normalised_path = path.replace("\\", "/").replace("//", "/")
    if not normalised_path:
        return False

    normalised_pattern = normalise_path_pattern(pattern)
    matcher = compile_path_pattern(normalised_pattern, case_sensitive=case_sensitive)
    if matcher.fullmatch(normalised_path):
        return True
    if normalised_pattern.startswith("/"):
        return False

    separator = normalised_path.find("/")
    while separator != -1:
        if matcher.fullmatch(normalised_path[separator + 1 :]):
            return True
        separator = normalised_path.find("/", separator + 1)
    return False


def _outcome(match: Callable[[str, str], bool], path: str, pattern: str) -> Outcome:
    try:
        return match(path, pattern)
    except re.error as error:
        return type(error)


def _spelled_out(pattern: str) -> set[str]:
    """Paths a pattern is meant to cover: each ``**/`` and a trailing ``**`` written out as 0 to 2 directories."""

    def first_member(match: re.Match[str]) -> str:
        body = match.group(1)
        return "z" if body.startswith("!") else body[0]

    spelled: set[str] = set()
    for directories, tail in itertools.product(("", "a/", "a/b/"), ("", "x", "x/y")):
        text = pattern.replace("**/", directories)
        if text.endswith("**"):
            text = text[:-2] + tail
        text = re.sub(r"\[([^\]]+)\]", first_member, text).replace("*", "x").replace("?", "y")
        spelled.add(text)
    return spelled


def _respellings(path: str) -> Iterator[str]:
    for prefix, spelling in itertools.product(PREFIXES, SPELLINGS):
        yield spelling(prefix + path)


@functools.cache
def _plain_paths() -> tuple[str, ...]:
    spelled = set().union(*(_spelled_out(pattern) for pattern in ALL_PATTERNS))
    return tuple(sorted(spelled | set(ADVERSARIAL_PATHS)))


@functools.cache
def _prefixed_paths() -> tuple[str, ...]:
    return tuple(sorted({prefix + path for prefix in PREFIXES for path in _plain_paths()}))


def _differing_pairs(case_sensitive: bool) -> list[tuple[str, str, Outcome, Outcome]]:
    """Every (path, pattern) pair on which the single pass and the retry oracle give different answers."""

    def retry(path: str, pattern: str) -> bool:
        return _retry_matches(path, pattern, case_sensitive=case_sensitive)

    def single_pass(path: str, pattern: str) -> bool:
        return path_matches_pattern(path, pattern, case_sensitive=case_sensitive)

    prefixed = set(_prefixed_paths())
    differing: list[tuple[str, str, Outcome, Outcome]] = []
    for pattern in ALL_PATTERNS:
        # Every pattern meets every path under every prefix; the paths it is meant to cover also meet it in every
        # respelling (case, separators, doubled and trailing slashes).
        own = {respelled for spelled in _spelled_out(pattern) for respelled in _respellings(spelled)}
        for path in (*_prefixed_paths(), *sorted(own - prefixed)):
            expected = _outcome(retry, path, pattern)
            actual = _outcome(single_pass, path, pattern)
            if expected != actual:
                differing.append((path, pattern, expected, actual))
    return differing


@pytest.mark.parametrize("case_sensitive", [False, True])
def test_single_pass_gives_the_retry_verdict_on_every_pair(case_sensitive: bool) -> None:
    differing = _differing_pairs(case_sensitive)

    assert differing == [], f"{len(differing)} differing pairs, first: {differing[:5]}"


def test_the_corpus_has_both_verdicts_for_most_patterns() -> None:
    """A corpus that only ever answers one way would make the equivalence above vacuous."""
    both = [
        pattern
        for pattern in ALL_PATTERNS
        if {path_matches_pattern(path, pattern) for path in _plain_paths()} == {True, False}
    ]

    assert len(both) >= len(ALL_PATTERNS) - 5


@pytest.mark.parametrize("pattern", UNUSABLE_PATTERNS)
def test_an_unusable_pattern_fails_the_way_the_retry_form_fails(pattern: str) -> None:
    for path in ("a/b", "x", "/a/b/c", "a\nb"):
        expected = _outcome(lambda p, q: _retry_matches(p, q, case_sensitive=False), path, pattern)
        actual = _outcome(path_matches_pattern, path, pattern)

        assert expected == actual
        assert isinstance(actual, type)
        assert issubclass(actual, re.error)


@pytest.mark.parametrize("pattern", UNUSABLE_PATTERNS)
def test_an_empty_path_is_refused_before_the_pattern_is_read(pattern: str) -> None:
    assert path_matches_pattern("", pattern) is False


@pytest.mark.parametrize("pattern", [pattern for pattern in BUILT_IN_PATTERNS if not pattern.startswith("/")])
def test_the_lead_in_absorbs_a_leading_recursive_group(pattern: str) -> None:
    base = compile_path_pattern(normalise_path_pattern(pattern), case_sensitive=False).pattern
    aligned = _compile_aligned(normalise_path_pattern(pattern), False).pattern

    assert aligned == _ANY_DEPTH_LEAD_IN + base.removeprefix(_RECURSIVE_DIR)
    # Two unbounded groups in a row would make the match try every split of the leading segments between them.
    assert not aligned.startswith(_RECURSIVE_DIR)
    assert not aligned.startswith(_ANY_DEPTH_LEAD_IN + _RECURSIVE_DIR)


def test_an_absolute_pattern_takes_no_lead_in() -> None:
    assert _compile_aligned("/etc/*", True) is compile_path_pattern("/etc/*", case_sensitive=True)
    assert path_matches_pattern("/repo/etc/passwd", "/etc/*") is False


def test_the_aligned_pattern_keeps_the_case_flag() -> None:
    assert _compile_aligned(".env", False).flags & re.IGNORECASE
    assert not _compile_aligned(".env", True).flags & re.IGNORECASE
    assert path_matches_pattern("a/.ENV", ".env") is True
    assert path_matches_pattern("a/.ENV", ".env", case_sensitive=True) is False


def _cpu_ms(patterns: Iterable[str], path: str) -> float:
    started = time.process_time()
    for pattern in patterns:
        path_matches_pattern(path, pattern)
    return (time.process_time() - started) * 1000


def test_protected_patterns_stay_cheap_on_a_2040_segment_path() -> None:
    path = "a/" * 2040 + "x.txt"
    for pattern in PROTECTED_PATTERNS:
        path_matches_pattern("a/b", pattern)

    assert len(PROTECTED_PATTERNS) == 27
    assert _cpu_ms(PROTECTED_PATTERNS, path) <= 50


def test_the_adversarial_shape_stays_cheap_on_every_built_in_pattern() -> None:
    path = ".git/modules/" * 157 + "a/" * 1026 + "zz"
    for pattern in BUILT_IN_PATTERNS:
        path_matches_pattern("a/b", pattern)

    assert len(path) == 4095
    assert _cpu_ms(BUILT_IN_PATTERNS, path) <= 200


def test_a_user_pattern_with_several_recursive_groups_stays_cheap() -> None:
    path = "a/" * 2040 + "zz"
    path_matches_pattern("a/b", "**/a/**/b/**/c")

    assert _cpu_ms(["**/a/**/b/**/c"], path) <= 500
