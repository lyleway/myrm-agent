"""``is_special_file`` and the canonical step 5 of ``is_blocked_device_path``.

``is_special_file`` is the stat check of ``is_blocked_device_path`` as a predicate of its own, so the MCP path floor
can ask it of both readings of a path, and ``is_blocked_device_path`` answers as the predicate does. Step 5 compares the
canonical path with the special filesystem roots as text instead of resolving both sides again.
"""

from __future__ import annotations

import os
import shutil
import socket
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.path import (
    is_blocked_device_path,
    is_canonical_subpath,
    is_special_file,
    is_within_boundary,
)

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="FIFOs, sockets and device files are POSIX objects")
_ROOTS = ("/dev", "/proc", "/sys")


@pytest.fixture
def arena() -> Iterator[Path]:
    """A short directory: a socket path must fit in ``sun_path`` (104 bytes on macOS), which a pytest tmp path may not."""
    directory = Path(tempfile.mkdtemp(prefix="sp", dir="/tmp")).resolve()
    yield directory
    shutil.rmtree(directory, ignore_errors=True)


@pytest.fixture
def specials(arena: Path) -> Iterator[dict[str, Path]]:
    """A FIFO, a socket and a link to each, beside ordinary files; the socket stays bound while the test runs."""
    os.mkfifo(arena / "pipe")
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(arena / "s.sock"))
    (arena / "plain.txt").write_text("x")
    os.symlink("pipe", arena / "link_to_pipe")
    os.symlink(arena / "s.sock", arena / "link_to_sock")
    os.symlink("missing", arena / "dangling")
    os.symlink("loop", arena / "loop")
    yield {
        name: arena / name
        for name in ("pipe", "s.sock", "plain.txt", "link_to_pipe", "link_to_sock", "dangling", "loop")
    }
    listener.close()


@POSIX_ONLY
class TestIsSpecialFile:
    @pytest.mark.parametrize("name", ["pipe", "s.sock"])
    @pytest.mark.parametrize("follow", [False, True])
    def test_a_fifo_and_a_socket_are_special_either_way(
        self, specials: dict[str, Path], name: str, follow: bool
    ) -> None:
        assert is_special_file(str(specials[name]), follow_symlinks=follow)

    def test_a_character_device_is_special(self) -> None:
        assert is_special_file("/dev/null")
        assert is_special_file("/dev/null", follow_symlinks=True)

    @pytest.mark.parametrize("name", ["link_to_pipe", "link_to_sock"])
    def test_a_link_to_one_is_the_link_unless_followed(self, specials: dict[str, Path], name: str) -> None:
        assert not is_special_file(str(specials[name]))
        assert is_special_file(str(specials[name]), follow_symlinks=True)

    def test_a_spelling_that_crosses_a_link_before_a_dot_dot_names_another_file_to_the_system(
        self, specials: dict[str, Path], arena: Path
    ) -> None:
        """The system follows ``lnk`` before it applies ``..``; the text reads ``..`` first. Each answers for its own."""
        (arena / "deep" / "er").mkdir(parents=True)
        os.symlink(arena / "deep" / "er", arena / "lnk")
        spelled = f"{arena}/lnk/../pipe"
        assert not is_special_file(spelled)
        assert is_special_file(os.path.normpath(spelled), follow_symlinks=True)

    @pytest.mark.parametrize("name", ["plain.txt", "dangling", "loop"])
    @pytest.mark.parametrize("follow", [False, True])
    def test_an_ordinary_dangling_or_looping_name_is_not_special(
        self, specials: dict[str, Path], name: str, follow: bool
    ) -> None:
        assert not is_special_file(str(specials[name]), follow_symlinks=follow)

    @pytest.mark.parametrize("follow", [False, True])
    def test_a_directory_and_a_missing_name_and_text_no_file_can_be_named_by_are_not_special(
        self, arena: Path, follow: bool
    ) -> None:
        for text in (str(arena), str(arena / "missing"), "a\x00b", "\ud800"):
            assert not is_special_file(text, follow_symlinks=follow)


@POSIX_ONLY
class TestBlockedDevicePathAnswers:
    """``is_blocked_device_path`` blocks what the predicate calls special and the special roots, nothing else."""

    def test_a_fifo_and_a_socket_are_blocked_and_a_link_to_one_is_not(self, specials: dict[str, Path]) -> None:
        assert is_blocked_device_path(str(specials["pipe"]))
        assert is_blocked_device_path(str(specials["s.sock"]))
        assert not is_blocked_device_path(str(specials["link_to_pipe"]))
        assert not is_blocked_device_path(str(specials["plain.txt"]))

    @pytest.mark.parametrize(
        ("text", "blocked"),
        [
            ("/dev/null", True),
            ("/dev", True),
            ("/dev/", True),
            ("/proc/self/environ", True),
            ("/sys/kernel", True),
            ("/devices/x", False),
            ("/etc/hosts", False),
            ("/tmp/notes.txt", False),
            ("//./NUL", True),
            ("a\x00b", False),
            ("~\x00/x", False),
            ("~\udc00", False),
        ],
    )
    def test_the_text_and_special_root_answers(self, text: str, blocked: bool) -> None:
        assert is_blocked_device_path(text) is blocked

    def test_a_link_into_a_special_root_is_blocked_whether_the_link_is_relative_or_absolute(self, arena: Path) -> None:
        os.symlink("/dev", arena / "abs_dev")
        os.symlink(os.path.relpath("/dev", arena), arena / "rel_dev")
        for link in ("abs_dev", "rel_dev"):
            assert is_blocked_device_path(str(arena / link / "null"))
            assert is_blocked_device_path(str(arena / link / "missing" / "deeper"))


@POSIX_ONLY
class TestStep5ComparesCanonicalText:
    """Step 5 compares the canonical path with the root's ``realpath`` as text.

    It answers as ``is_within_boundary(real, root)`` does for every text of the corpus below.
    """

    @staticmethod
    def _corpus(arena: Path) -> Iterator[str]:
        os.symlink("/dev", arena / "abs_dev")
        os.symlink(os.path.relpath("/sys", arena), arena / "rel_sys")
        yield from (
            "/",
            "/dev",
            "/dev/null",
            "/dev/a/b/c",
            "/devfoo",
            "/dev2/x",
            "/proc",
            "/proc/1/status",
            "/procs/x",
            "/sys",
            "/sys/kernel/x",
            "/system/x",
            "/etc",
            "/tmp/../dev/null",
            "//dev/null",
            "/dev/./null",
            str(arena / "abs_dev" / "null"),
            str(arena / "rel_sys" / "kernel"),
            str(arena / "missing"),
            *("/tmp/" + "/".join(["a"] * depth) + "/x.txt" for depth in (10, 100, 400, 1000)),
        )

    def test_the_text_comparison_answers_as_resolving_both_sides_does(self, arena: Path) -> None:
        for text in self._corpus(arena):
            real = os.path.realpath(text)
            expected = any(is_within_boundary(real, root) for root in _ROOTS)
            actual = any(is_canonical_subpath(real, os.path.realpath(root)) for root in _ROOTS)
            assert actual is expected, text

    def test_a_root_that_became_a_link_after_import_is_followed_on_the_next_call(
        self, arena: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The roots are resolved per call and kept nowhere: a root that is a link reaches the place it leads to."""
        target = arena / "elsewhere"
        target.mkdir()
        os.symlink(target, arena / "devlink")
        monkeypatch.setattr(
            "myrm_agent_harness.core.security.path.filesystem._POSIX_SPECIAL_FILESYSTEM_ROOTS",
            (str(arena / "devlink"),),
        )
        assert is_blocked_device_path(str(target / "x"))
        assert not is_blocked_device_path(str(arena / "other"))
