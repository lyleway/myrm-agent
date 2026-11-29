"""Where the copies live and how a chat's paths move between a folder and its copy.

[INPUT]
- app.services.workspace.session_worktree.paths (POS: the path rules under test)

[OUTPUT]
- Coverage that a copy of two same-named repositories stays apart, that only a path strictly below the host's directory
  counts as a copy (a symlink out of it does not), what lies within a folder, that a path moves between two roots without
  leaving them, and that access roots which end up in one place are listed once

[POS]
The deletion of a copy needs no list of folders the app may delete, only this one question: is the path below the host's
directory. These tests are the guard for that answer.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.services.workspace.session_worktree.paths import (
    first_of_each_path,
    is_session_worktree_path,
    is_within,
    preferred_branch,
    remap,
    worktree_path_for,
    worktrees_root,
)


def test_the_copies_live_below_a_directory_of_the_host(home: Path) -> None:
    assert worktrees_root() == home.resolve() / "session-worktrees"


def test_a_copy_is_named_after_its_chat_and_repository(home: Path) -> None:
    path = worktree_path_for("chat-1", "/work/app")

    assert path.parent == worktrees_root() / "chat-1"
    assert path.name.startswith("app-")


def test_a_copy_directory_ends_with_a_short_hash_of_the_repository_path(home: Path) -> None:
    assert re.fullmatch(r"app-[0-9a-f]{8}", worktree_path_for("chat-1", "/work/app").name)


@pytest.mark.parametrize("source_root", ["/work/...", "/work/---", "/work/.-."])
def test_a_repository_name_without_a_usable_character_is_called_repo(home: Path, source_root: str) -> None:
    assert re.fullmatch(r"repo-[0-9a-f]{8}", worktree_path_for("chat-1", source_root).name)


def test_two_repositories_with_one_name_get_different_copies(home: Path) -> None:
    assert worktree_path_for("chat-1", "/work/a/app") != worktree_path_for("chat-1", "/work/b/app")


def test_the_same_repository_always_gets_the_same_copy_path(home: Path) -> None:
    assert worktree_path_for("chat-1", "/work/app") == worktree_path_for("chat-1", "/work/app")


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "../x", "a\\b", "-x", "x" * 129, "with space"])
def test_a_chat_id_that_cannot_name_a_directory_is_refused(home: Path, name: str) -> None:
    with pytest.raises(ValueError):
        worktree_path_for(name, "/work/app")


def test_a_repository_name_that_is_not_a_safe_directory_name_is_made_one(home: Path) -> None:
    path = worktree_path_for("chat-1", "/work/my app (copy)")

    assert path.name.startswith("my-app-copy-")
    assert path.parent == worktrees_root() / "chat-1"


@pytest.mark.parametrize(
    "chat_id, expected",
    [("0123456789abcdef", "myrm/chat-01234567"), ("ab", "myrm/chat-ab"), ("a.b.c.d.e.f.g", "myrm/chat-a.b.c.d")],
)
def test_the_branch_of_a_chat_is_built_from_the_start_of_its_id(chat_id: str, expected: str) -> None:
    assert preferred_branch(chat_id) == expected


def test_a_path_below_the_directory_is_a_copy(home: Path) -> None:
    copy = worktrees_root() / "chat-1" / "app-1234abcd"
    copy.mkdir(parents=True)

    assert is_session_worktree_path(str(copy))
    assert is_session_worktree_path(str(copy / "src" / "missing"))


def test_the_directory_itself_and_what_is_outside_it_are_not_copies(home: Path, tmp_path: Path) -> None:
    worktrees_root().mkdir()

    assert not is_session_worktree_path(str(worktrees_root()))
    assert not is_session_worktree_path(str(home))
    assert not is_session_worktree_path(str(tmp_path / "elsewhere"))
    assert not is_session_worktree_path(str(worktrees_root().parent / "session-worktrees-other" / "x"))


def test_a_symlink_below_the_directory_that_leads_out_is_not_a_copy(home: Path, tmp_path: Path) -> None:
    precious = tmp_path / "precious"
    precious.mkdir()
    (worktrees_root() / "chat-1").mkdir(parents=True)
    link = worktrees_root() / "chat-1" / "link"
    link.symlink_to(precious)

    assert not is_session_worktree_path(str(link))
    assert not is_session_worktree_path(str(link / "file"))


def test_a_path_with_dots_that_climbs_out_of_the_directory_is_not_a_copy(home: Path) -> None:
    worktrees_root().mkdir()

    assert not is_session_worktree_path(str(worktrees_root() / "chat-1" / ".." / ".." / "host"))


def test_a_path_moves_to_the_same_place_below_another_root(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    (old / "src").mkdir(parents=True)

    assert remap(str(old / "src"), str(old), str(new)) == str(new / "src")
    assert remap(str(old), str(old), str(new)) == str(new)


def test_a_root_named_through_a_symlink_moves_a_path_all_the_same(tmp_path: Path) -> None:
    real, link, new = tmp_path / "real", tmp_path / "link", tmp_path / "new"
    (real / "src").mkdir(parents=True)
    link.symlink_to(real)

    assert remap(str(real / "src"), str(link), str(new)) == str(new / "src")
    assert remap(str(link / "src"), str(real), str(new)) == str(new / "src")


def test_a_path_outside_the_old_root_does_not_move(tmp_path: Path) -> None:
    old, other = tmp_path / "old", tmp_path / "other"
    old.mkdir()
    other.mkdir()

    assert remap(str(other / "src"), str(old), str(tmp_path / "new")) is None


def test_a_sibling_whose_name_starts_like_the_old_root_does_not_move(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app-two").mkdir()

    assert remap(str(tmp_path / "app-two"), str(tmp_path / "app"), str(tmp_path / "new")) is None


def test_a_path_that_reaches_the_old_root_through_a_symlink_moves_too(tmp_path: Path) -> None:
    old = tmp_path / "old"
    (old / "src").mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(old)

    assert remap(str(alias / "src"), str(old), str(tmp_path / "new")) == str(tmp_path / "new" / "src")


def test_a_folder_is_within_itself_and_what_lies_below_it(tmp_path: Path) -> None:
    (tmp_path / "app" / "src").mkdir(parents=True)

    assert is_within(str(tmp_path / "app"), str(tmp_path / "app"))
    assert is_within(str(tmp_path / "app" / "src"), str(tmp_path / "app"))
    assert is_within(str(tmp_path / "app" / "missing" / "file.txt"), str(tmp_path / "app"))


def test_a_sibling_or_a_parent_is_not_within(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app-two").mkdir()

    assert not is_within(str(tmp_path / "app-two"), str(tmp_path / "app"))
    assert not is_within(str(tmp_path), str(tmp_path / "app"))


def test_a_path_is_within_a_folder_it_reaches_through_a_symlink(tmp_path: Path) -> None:
    (tmp_path / "app" / "src").mkdir(parents=True)
    (tmp_path / "alias").symlink_to(tmp_path / "app")

    assert is_within(str(tmp_path / "alias" / "src"), str(tmp_path / "app"))
    assert is_within(str(tmp_path / "app" / "src"), str(tmp_path / "alias"))


class TestFirstOfEachPath:
    def test_a_repeated_path_is_listed_once_as_its_first_entry_in_the_order_they_came(self) -> None:
        roots = [
            {"path": "/work/b", "writable": True, "label": "first b"},
            {"path": "/work/a", "writable": False, "label": "a"},
            {"path": "/work/b", "writable": False, "label": "second b"},
        ]

        assert first_of_each_path(roots) == [roots[0], roots[1]]

    def test_roots_without_a_repeat_come_back_as_they_were(self) -> None:
        roots = [{"path": "/work/a", "writable": True}, {"path": "/work/b", "writable": False}]

        assert first_of_each_path(roots) == roots

    def test_the_answer_is_a_copy_the_caller_may_change(self) -> None:
        roots = [{"path": "/work/a", "writable": True}]

        first_of_each_path(roots)[0]["path"] = "/changed"

        assert roots == [{"path": "/work/a", "writable": True}]

    def test_there_is_nothing_to_list_for_no_roots(self) -> None:
        assert first_of_each_path([]) == []
