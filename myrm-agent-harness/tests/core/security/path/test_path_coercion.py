"""Runtime path coercion — the type guard in front of every path check.

Mirrors `core.security.path.path_coercion`; the isolation of text content from the path checks, which spans
modules, lives in `test_containment`.
"""

from pathlib import Path
from unittest.mock import MagicMock

from myrm_agent_harness.core.security.path import coerce_filesystem_path


class TestCoerceFilesystemPath:
    """Test coerce_filesystem_path() runtime type guard."""

    def test_none_and_empty_string(self) -> None:
        assert coerce_filesystem_path(None) is None
        assert coerce_filesystem_path("") is None
        assert coerce_filesystem_path("   ") is None

    def test_str_and_path(self) -> None:
        assert coerce_filesystem_path("/tmp/ws") == Path("/tmp/ws")
        assert coerce_filesystem_path(Path("/tmp/ws")) == Path("/tmp/ws")

    def test_rejects_magicmock_and_arbitrary_objects(self) -> None:
        assert coerce_filesystem_path(MagicMock()) is None
        assert coerce_filesystem_path(123) is None
        assert coerce_filesystem_path(["/tmp/ws"]) is None
