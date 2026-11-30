"""The tree scan keeps an entry only when its resolved path lies inside the resolved boundary.

The scan compares the two resolved paths as text. The cases hold that comparison to the verdicts of
``_is_within_boundary``, which resolves both sides for every entry, and state what the entries are: a link that leaves
the boundary, a link that stays inside it, and a sibling folder whose name begins with the boundary's name.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from myrm_agent_harness.agent.security import path_security

from app.api.files.browse.common import _MAX_ENTRIES, FileEntry, _is_within_boundary
from app.api.files.browse.listing import _list_tree, _scan_tree

pytestmark = pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs a privilege on Windows")

FOLDERS = 20
FILES_PER_FOLDER = 24
ROOT_FILES = 20
UNCAPPED = 10_000


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """500 ordinary files, links leaving the workspace, links staying in it, and entries the scan skips by name."""
    root = tmp_path / "ws"
    sibling = tmp_path / "ws2"
    outside = tmp_path / "outside"
    for folder in (root, sibling, outside):
        folder.mkdir()
    for index in range(FOLDERS):
        package = root / f"pkg_{index:02d}"
        package.mkdir()
        for number in range(FILES_PER_FOLDER):
            (package / f"mod_{number:02d}.py").write_text("x")
    for number in range(ROOT_FILES):
        (root / f"root_{number:02d}.txt").write_text("x")
    (outside / "secret.txt").write_text("secret")
    (sibling / "leak.txt").write_text("leak")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "dep.js").write_text("x")
    (root / ".hidden").write_text("x")
    (root / "id_rsa").write_text("x")
    (root / "pkg_00" / "key.pem").write_text("x")
    (root / "link_out").symlink_to(outside, target_is_directory=True)
    (root / "link_sibling").symlink_to(sibling, target_is_directory=True)
    (root / "link_file_out").symlink_to(outside / "secret.txt")
    (root / "link_in").symlink_to(root / "pkg_01", target_is_directory=True)
    (root / "link_file_in").symlink_to(root / "root_00.txt")
    return root


def _scan(root: Path, depth: int = 2, max_entries: int = UNCAPPED) -> list[FileEntry]:
    boundary = os.path.realpath(root)
    return _scan_tree(boundary, boundary, 1, depth, [0], max_entries)


def _names(entries: list[FileEntry]) -> set[str]:
    names: set[str] = set()
    for entry in entries:
        names.add(entry.name)
        names |= _names(entry.children or [])
    return names


def _use_the_resolving_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the scan the reference check that resolves both the boundary and the entry on every call."""
    monkeypatch.setattr(path_security, "is_canonical_subpath", _is_within_boundary)


@pytest.mark.parametrize("link", ["link_out", "link_sibling", "link_file_out"])
def test_a_link_leading_out_of_the_workspace_is_left_out(workspace: Path, link: str) -> None:
    names = _names(_scan(workspace))

    assert link not in names
    assert not names & {"secret.txt", "leak.txt"}


@pytest.mark.parametrize("link", ["link_in", "link_file_in"])
def test_a_link_staying_inside_the_workspace_is_kept(workspace: Path, link: str) -> None:
    assert link in _names(_scan(workspace))


@pytest.mark.parametrize("max_entries", [UNCAPPED, _MAX_ENTRIES])
def test_the_scan_gives_what_the_resolving_check_gives(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, max_entries: int
) -> None:
    by_text = _scan(workspace, max_entries=max_entries)
    _use_the_resolving_check(monkeypatch)
    by_resolving = _scan(workspace, max_entries=max_entries)

    assert by_text == by_resolving
    assert len(by_text) >= FOLDERS
    assert sum(len(entry.children or []) for entry in by_text) >= FILES_PER_FOLDER


def test_the_scan_does_not_resolve_the_boundary_again(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: str, **_kwargs: str) -> bool:
        raise AssertionError("the scan resolved the boundary and the entry again")

    monkeypatch.setattr(path_security, "is_within_boundary", refuse)

    assert _scan(workspace)


def test_a_workspace_reached_through_a_link_lists_the_entries_of_its_target(workspace: Path) -> None:
    """The boundary the scan receives is the resolved workspace, so a path given through a link still matches."""
    via_link = workspace.parent / "via_link"
    via_link.symlink_to(workspace, target_is_directory=True)

    through_link = _list_tree(str(via_link), 2)
    direct = _list_tree(str(workspace), 2)

    assert through_link == direct
    assert through_link.root == os.path.realpath(workspace)
    assert through_link.entries
