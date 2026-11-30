"""Reading a working tree: its status against the branch, and the two sides of every changed file.

[INPUT]
- toolkits.git_workspace (POS: repository_status / change_diffs / commits_ahead)

[OUTPUT]
- Real ``git`` runs: each kind of change is reported once with the right kind; branch, upstream and ahead/behind come
  from git; a binary or oversized file carries no text; a symlink is never followed out of the repository; long lists
  are cut and flagged; a commit count is a number only when git said one, and a revision is never read as an option.

[POS]
Behaviour tests for ``status``: the review screen and the delivery step trust these reads.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.safe_git import GitHardeningError
from myrm_agent_harness.toolkits.git_workspace import (
    ChangedFile,
    ChangeKind,
    ProcessResult,
    change_diffs,
    commits_ahead,
    repository_status,
)
from myrm_agent_harness.toolkits.git_workspace import status as status_module
from myrm_agent_harness.toolkits.git_workspace.status import _line_counts, _parse_status, _tracked_changes
from tests.support.git_probe import git


def _by_path(items: tuple) -> dict:  # type: ignore[type-arg]
    return {item.path: item for item in items}


async def test_a_clean_repository_is_not_dirty(repo: Path) -> None:
    status = await repository_status(str(repo))

    assert status is not None
    assert status.root == str(repo.resolve())
    assert status.branch == "main"
    assert status.head is not None
    assert status.upstream is None
    assert (status.ahead, status.behind) == (0, 0)
    assert status.dirty is False
    assert status.truncated is False


async def test_every_kind_of_change_is_reported_with_its_kind(repo: Path) -> None:
    (repo / "keep.txt").write_text("keep\n")
    (repo / "gone.txt").write_text("gone\n")
    (repo / "old-name.txt").write_text("a long enough line of content to be tracked as a rename\n" * 5)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "more files")

    (repo / "f.txt").write_text("edited\n")
    (repo / "gone.txt").unlink()
    git(repo, "mv", "old-name.txt", "new-name.txt")
    (repo / "added.txt").write_text("staged\n")
    git(repo, "add", "added.txt")
    (repo / "loose.txt").write_text("untracked\n")

    status = await repository_status(str(repo))

    assert status is not None
    files = _by_path(status.files)
    assert files["f.txt"].kind is ChangeKind.MODIFIED
    assert files["gone.txt"].kind is ChangeKind.DELETED
    assert files["new-name.txt"].kind is ChangeKind.RENAMED
    assert files["new-name.txt"].original_path == "old-name.txt"
    assert files["added.txt"].kind is ChangeKind.ADDED
    assert files["loose.txt"].kind is ChangeKind.UNTRACKED
    assert "keep.txt" not in files
    assert status.dirty is True


async def test_a_merge_conflict_is_reported_as_conflicted(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "topic")
    (repo / "f.txt").write_text("topic\n")
    git(repo, "commit", "-q", "-am", "topic")
    git(repo, "checkout", "-q", "main")
    (repo / "f.txt").write_text("main\n")
    git(repo, "commit", "-q", "-am", "main")
    subprocess.run(["git", "-C", str(repo), "merge", "topic"], capture_output=True, check=False)

    status = await repository_status(str(repo))

    assert status is not None
    assert _by_path(status.files)["f.txt"].kind is ChangeKind.CONFLICTED


async def test_upstream_and_divergence_come_from_git(repo: Path, bare_remote: Path) -> None:
    git(repo, "remote", "add", "origin", str(bare_remote))
    git(repo, "-c", "protocol.file.allow=always", "push", "-q", "-u", "origin", "main")
    (repo / "local.txt").write_text("l")
    git(repo, "add", "local.txt")
    git(repo, "commit", "-q", "-m", "local")

    status = await repository_status(str(repo))

    assert status is not None
    assert status.upstream == "origin/main"
    assert (status.ahead, status.behind) == (1, 0)


async def test_a_detached_head_has_no_branch(repo: Path) -> None:
    git(repo, "checkout", "-q", "--detach", "HEAD")

    status = await repository_status(str(repo))

    assert status is not None
    assert status.branch is None
    assert status.head is not None


async def test_a_repository_without_commits_has_no_head(tmp_path: Path) -> None:
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    git(fresh, "init", "-q", "-b", "main")
    (fresh / "a.txt").write_text("a")

    status = await repository_status(str(fresh))

    assert status is not None
    assert status.head is None
    assert status.branch == "main"
    assert [f.path for f in status.files] == ["a.txt"]


async def test_a_directory_that_is_not_a_repository_has_no_status(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    assert await repository_status(str(plain)) is None


async def test_a_subdirectory_reports_the_repository_root(repo: Path) -> None:
    (repo / "pkg").mkdir()

    status = await repository_status(str(repo / "pkg"))

    assert status is not None
    assert status.root == str(repo.resolve())


async def test_a_long_list_is_cut_and_flagged(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status_module, "MAX_STATUS_FILES", 3)
    for index in range(5):
        (repo / f"u{index}.txt").write_text("x")

    status = await repository_status(str(repo))

    assert status is not None
    assert len(status.files) == 3
    assert status.truncated is True


async def test_a_listing_cut_by_the_output_cap_loses_whole_entries_only(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = {f"untracked-file-{index:03}.txt" for index in range(60)}
    for name in names:
        (repo / name).write_text("x")
    monkeypatch.setattr(status_module, "LISTING_OUTPUT_BYTES", 700)

    status = await repository_status(str(repo))

    assert status is not None
    assert status.truncated is True
    reported = {change.path for change in status.files}
    assert reported and reported < names, "some entries, every one of them whole"


async def test_diffs_cut_by_the_output_cap_lose_whole_entries_only(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names = {f"untracked-file-{index:03}.txt" for index in range(60)}
    for name in names:
        (repo / name).write_text("x")
    monkeypatch.setattr(status_module, "LISTING_OUTPUT_BYTES", 400)

    diffs, more = await change_diffs(str(repo))

    assert more is True
    assert diffs and {d.path for d in diffs} < names


def test_a_status_cut_between_a_rename_and_the_path_it_came_from_drops_the_rename() -> None:
    output = "# branch.head main\0? kept.txt\0" + "2 R. N... 100644 100644 100644 a b R100 new.txt\0"

    _, files, truncated = _parse_status(output, cut=True)

    assert [change.path for change in files] == ["kept.txt"]
    assert truncated is True


def test_a_status_cut_inside_a_path_drops_that_path() -> None:
    _, files, _ = _parse_status("? whole.txt\0? partial-pa", cut=True)

    assert [change.path for change in files] == ["whole.txt"]


def test_an_uncut_status_keeps_its_last_record() -> None:
    _, files, truncated = _parse_status("? first.txt\0? last.txt\0", cut=False)

    assert [change.path for change in files] == ["first.txt", "last.txt"]
    assert truncated is False


def test_name_status_records_that_end_early_are_not_misread() -> None:
    assert _tracked_changes("M\0a.txt\0R100\0old.txt\0", cut=False) == [ChangedFile("a.txt", ChangeKind.MODIFIED)]
    assert _tracked_changes("M\0a.txt\0M\0b.tx", cut=True) == [ChangedFile("a.txt", ChangeKind.MODIFIED)]
    assert _tracked_changes("M\0a.txt\0M\0b.txt\0", cut=False) == [
        ChangedFile("a.txt", ChangeKind.MODIFIED),
        ChangedFile("b.txt", ChangeKind.MODIFIED),
    ]


def test_numstat_records_that_end_early_are_not_misread() -> None:
    counts, binary = _line_counts("1\t2\ta.txt\0-\t-\tb.bin\0" + "3\t0\t\0old.txt\0", cut=False)

    assert counts == {"a.txt": (1, 2), "b.bin": (0, 0)}
    assert binary == frozenset({"b.bin"})
    assert _line_counts("1\t2\ta.txt\0" + "5\t5\tpartial", cut=True)[0] == {"a.txt": (1, 2)}


async def test_diffs_carry_both_sides_of_edited_added_deleted_and_untracked_files(repo: Path) -> None:
    (repo / "gone.txt").write_text("bye\n")
    git(repo, "add", "gone.txt")
    git(repo, "commit", "-q", "-m", "gone")
    (repo / "f.txt").write_text("one\ntwo\n")
    (repo / "gone.txt").unlink()
    (repo / "fresh.txt").write_text("a\nb\n")

    diffs, more = await change_diffs(str(repo))

    files = _by_path(diffs)
    assert more is False
    assert (files["f.txt"].original, files["f.txt"].current) == ("one\n", "one\ntwo\n")
    assert (files["f.txt"].additions, files["f.txt"].deletions) == (1, 0)
    assert files["gone.txt"].kind is ChangeKind.DELETED
    assert (files["gone.txt"].original, files["gone.txt"].current) == ("bye\n", None)
    assert files["fresh.txt"].kind is ChangeKind.ADDED
    assert (files["fresh.txt"].original, files["fresh.txt"].current) == (None, "a\nb\n")
    assert files["fresh.txt"].additions == 2


async def test_diffs_against_a_base_include_what_was_already_committed(repo: Path) -> None:
    base = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    (repo / "later.txt").write_text("later\n")
    git(repo, "add", "later.txt")
    git(repo, "commit", "-q", "-m", "later")

    assert (await change_diffs(str(repo)))[0] == ()

    diffs, _ = await change_diffs(str(repo), base=base)

    assert [d.path for d in diffs] == ["later.txt"]
    assert diffs[0].kind is ChangeKind.ADDED


async def test_a_rename_is_one_entry_with_the_old_side(repo: Path) -> None:
    (repo / "big.txt").write_text("a line that is long enough to count as the same file\n" * 6)
    git(repo, "add", "big.txt")
    git(repo, "commit", "-q", "-m", "big")
    git(repo, "mv", "big.txt", "renamed.txt")

    diffs, _ = await change_diffs(str(repo))

    assert [(d.path, d.kind) for d in diffs] == [("renamed.txt", ChangeKind.RENAMED)]
    assert diffs[0].original is not None
    assert diffs[0].original == diffs[0].current


async def test_a_binary_file_carries_no_text(repo: Path) -> None:
    (repo / "blob.bin").write_bytes(b"\x00\x01\x02binary")
    git(repo, "add", "blob.bin")
    git(repo, "commit", "-q", "-m", "blob")
    (repo / "blob.bin").write_bytes(b"\x00\x01\x02binary-changed")
    (repo / "new.bin").write_bytes(b"\x00new")

    diffs, _ = await change_diffs(str(repo))

    files = _by_path(diffs)
    assert files["blob.bin"].binary is True
    assert (files["blob.bin"].original, files["blob.bin"].current) == (None, None)
    assert files["new.bin"].binary is True
    assert files["new.bin"].current is None


async def test_an_oversized_file_is_flagged_instead_of_loaded(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status_module, "MAX_SIDE_BYTES", 16)
    (repo / "f.txt").write_text("x" * 100 + "\n")

    diffs, _ = await change_diffs(str(repo))

    assert diffs[0].truncated is True
    assert (diffs[0].original, diffs[0].current) == (None, None)
    assert diffs[0].additions == 1


async def test_a_long_list_of_diffs_is_cut_and_flagged(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status_module, "MAX_DIFF_FILES", 2)
    for index in range(4):
        (repo / f"u{index}.txt").write_text("x")

    diffs, more = await change_diffs(str(repo))

    assert [d.path for d in diffs] == ["u0.txt", "u1.txt"]
    assert more is True


async def test_a_symlink_shows_its_target_text_and_never_the_file_it_points_at(repo: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n")
    (repo / "link.txt").symlink_to(secret)

    diffs, _ = await change_diffs(str(repo))

    assert diffs[0].current == str(secret)
    assert "TOP SECRET" not in (diffs[0].current or "")


def test_a_path_whose_directory_leads_out_of_the_repository_is_not_read(repo: Path, tmp_path: Path) -> None:
    """git never reports such a path (it does not walk through a symlinked directory), so the read guards itself."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("OUTSIDE\n")
    (repo / "pkg").symlink_to(outside)
    (repo / "plain").mkdir()
    (repo / "plain" / "x.txt").write_text("inside\n")

    escaping = status_module._read_current(str(repo), ChangedFile("pkg/x.txt", ChangeKind.MODIFIED))
    contained = status_module._read_current(str(repo), ChangedFile("plain/x.txt", ChangeKind.MODIFIED))

    assert escaping == (None, False, False)
    assert contained == ("inside\n", False, False)


async def test_an_option_is_never_a_base(repo: Path) -> None:
    with pytest.raises(ValueError, match="commit-ish"):
        await change_diffs(str(repo), base="--output=evil")


async def test_a_directory_that_is_not_a_repository_has_no_diffs(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    assert await change_diffs(str(plain)) == ((), False)


def _rev(repo: Path, ref: str = "HEAD") -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", ref], capture_output=True, text=True, check=True
    ).stdout.strip()


async def test_commits_ahead_counts_what_one_revision_has_and_the_other_lacks(repo: Path) -> None:
    base = _rev(repo)
    for name in ("a.txt", "b.txt"):
        (repo / name).write_text(name)
        git(repo, "add", name)
        git(repo, "commit", "-q", "-m", name)

    assert await commits_ahead(str(repo), "HEAD", base) == 2
    assert await commits_ahead(str(repo), base, "HEAD") == 0
    assert await commits_ahead(str(repo), "HEAD", "HEAD") == 0


async def test_commits_ahead_cannot_tell_for_a_revision_that_is_none_or_a_folder_that_is_no_repository(
    repo: Path, tmp_path: Path
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    assert await commits_ahead(str(repo), "no-such-branch", "HEAD") is None
    assert await commits_ahead(str(repo), "HEAD", "no-such-branch") is None
    assert await commits_ahead(str(plain), "HEAD", "HEAD") is None


async def test_commits_ahead_never_reads_a_revision_as_an_option(repo: Path, tmp_path: Path) -> None:
    # Read as an option, ``--output=<path>..HEAD`` writes a file whose name begins with ``<path>``.
    written = tmp_path / "written"

    assert await commits_ahead(str(repo), "HEAD", f"--output={written}") is None
    assert list(tmp_path.glob("written*")) == []


@pytest.mark.parametrize("failure", [TimeoutError(), GitHardeningError("cannot be neutralised")])
async def test_commits_ahead_cannot_tell_when_git_cannot_be_run_in_time_or_safely(
    repo: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    async def fails(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(status_module, "run_git", fails)

    assert await commits_ahead(str(repo), "HEAD", "HEAD") is None


@pytest.mark.parametrize(("code", "stdout"), [(1, "3\n"), (0, "three\n"), (0, "")])
async def test_commits_ahead_takes_a_number_only_from_a_command_that_succeeded_and_printed_one(
    repo: Path, monkeypatch: pytest.MonkeyPatch, code: int, stdout: str
) -> None:
    async def answers(*_args: object, **_kwargs: object) -> ProcessResult:
        return ProcessResult([], code, stdout, "")

    monkeypatch.setattr(status_module, "run_git", answers)

    assert await commits_ahead(str(repo), "HEAD", "HEAD") is None
