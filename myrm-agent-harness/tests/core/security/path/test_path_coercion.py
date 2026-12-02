"""Runtime path coercion — the type guard in front of every path check.

Mirrors `core.security.path.path_coercion`; the isolation of text content from the path checks, which spans
modules, lives in `test_containment`.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.core.security.path import (
    MAX_PATH_SEGMENTS,
    coerce_filesystem_path,
    exceeds_path_segment_limit,
    is_content_not_path,
)


class _Spelled:
    """A path-like object that is not a `Path`: it only answers ``__fspath__``."""

    def __fspath__(self) -> str:
        return "/tmp/ws"


class TestCoerceFilesystemPath:
    """Test coerce_filesystem_path() runtime type guard."""

    def test_none_and_empty_string(self) -> None:
        assert coerce_filesystem_path(None) is None
        assert coerce_filesystem_path("") is None
        assert coerce_filesystem_path("   ") is None

    def test_str_and_path(self) -> None:
        assert coerce_filesystem_path("/tmp/ws") == Path("/tmp/ws")
        assert coerce_filesystem_path(Path("/tmp/ws")) == Path("/tmp/ws")

    def test_accepts_a_path_like_object(self) -> None:
        assert coerce_filesystem_path(_Spelled()) == Path("/tmp/ws")

    def test_rejects_magicmock_and_arbitrary_objects(self) -> None:
        assert coerce_filesystem_path(MagicMock()) is None
        assert coerce_filesystem_path(123) is None
        assert coerce_filesystem_path(["/tmp/ws"]) is None


class TestIsContentNotPath:
    """Only text can be content: any other value is left to the type check that follows."""

    def test_values_that_are_not_text_are_never_content(self) -> None:
        for value in (None, 7, Path("a\nb"), ["a\nb"]):
            assert is_content_not_path(value) is False, value


class TestExceedsPathSegmentLimit:
    """The segment bound counts the segments the text names, not its separators or its length."""

    @pytest.mark.parametrize(
        ("text", "exceeds"),
        [
            ("", False),
            ("/", False),
            ("x.txt", False),
            ("/".join(["a"] * MAX_PATH_SEGMENTS), False),
            ("/".join(["a"] * (MAX_PATH_SEGMENTS + 1)), True),
            ("/" + "/".join(["a"] * MAX_PATH_SEGMENTS), False),
            ("/" + "/".join(["a"] * (MAX_PATH_SEGMENTS + 1)), True),
            ("\\".join(["a"] * MAX_PATH_SEGMENTS), False),
            ("\\".join(["a"] * (MAX_PATH_SEGMENTS + 1)), True),
            ("a/b\\" * 31 + "a/b", False),
            ("a/b\\" * 32 + "c", True),
            ("//".join(["a"] * MAX_PATH_SEGMENTS), False),
            ("/" * 100_000 + "x", False),
            ("a" * 1_000_000, False),
            ("a/" * 500_000 + "x.txt", True),
        ],
    )
    def test_boundary(self, text: str, exceeds: bool) -> None:
        assert exceeds_path_segment_limit(text) is exceeds

    def test_the_limit_is_twice_the_deepest_real_path_measured(self) -> None:
        assert MAX_PATH_SEGMENTS == 64
