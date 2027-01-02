"""The toolkit runs no program or transport a repository's own config names.

[INPUT]
- toolkits.git_workspace (POS: worktree / merge / branch / status helpers and the hardened runner)

[OUTPUT]
- Real ``git`` runs in repositories whose config or hooks name marker-writing programs: fsmonitor (for the dirty check,
  the status and the diffs), a merge driver, a partial clone's upload-pack and a ``reference-transaction`` hook each fire
  on the plain command and stay silent through the toolkit; a repository whose config cannot be neutralised is reported
  as unsafe.

[POS]
Wiring tests for the hardened runner: the spawn-site guards prove no bare spawn exists, these prove the hardened argv is
the one actually used by the flows a host runs outside any agent sandbox.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.git_workspace import (
    LandingStatus,
    WorktreeCreateError,
    WorktreeErrorReason,
    add_worktree,
    change_diffs,
    delete_branch,
    land_branch,
    repository_status,
    worktree_is_dirty,
)
from tests.support.git_probe import clear, fired, git, program

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX shell scripts")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)


async def test_a_status_check_does_not_run_the_repositorys_fsmonitor(repo: Path, markers: Path) -> None:
    (repo / "f.txt").write_text("two\n")
    _git(repo, "status", "--porcelain")  # an index must exist before git consults the monitor
    git(repo, "config", "core.fsmonitor", program(markers, "fsmonitor"))
    _git(repo, "status", "--porcelain")
    if "fsmonitor" not in fired(markers):
        pytest.skip("this git build does not run fsmonitor for `git status`")
    clear(markers)

    assert await worktree_is_dirty(str(repo)) is True
    assert fired(markers) == set()


async def test_reading_the_status_does_not_run_the_repositorys_fsmonitor(repo: Path, markers: Path) -> None:
    (repo / "f.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")
    _git(repo, "status", "--porcelain")
    git(repo, "config", "core.fsmonitor", program(markers, "fsmonitor"))
    _git(repo, "status", "--porcelain")
    if "fsmonitor" not in fired(markers):
        pytest.skip("this git build does not run fsmonitor for `git status`")
    clear(markers)

    status = await repository_status(str(repo))

    assert status is not None
    assert sorted(change.path for change in status.files) == ["f.txt", "new.txt"]
    assert fired(markers) == set()


async def test_reading_the_diffs_does_not_run_the_repositorys_fsmonitor(repo: Path, markers: Path) -> None:
    (repo / "f.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")
    _git(repo, "status", "--porcelain")
    git(repo, "config", "core.fsmonitor", program(markers, "fsmonitor"))
    _git(repo, "diff", "--name-status", "HEAD")
    if "fsmonitor" not in fired(markers):
        pytest.skip("this git build does not run fsmonitor for `git diff`")
    clear(markers)

    diffs, _more = await change_diffs(str(repo))

    assert sorted(diff.path for diff in diffs) == ["f.txt", "new.txt"]
    assert fired(markers) == set()


async def test_a_merge_driver_the_repository_names_does_not_run(repo: Path, markers: Path, tmp_path: Path) -> None:
    wt = await add_worktree(str(repo), "topic", str(tmp_path / "topic"), context="test")
    assert isinstance(wt, str)
    (Path(wt) / "f.txt").write_text("one\ntopic\n")
    git(Path(wt), "commit", "-q", "-am", "topic edits f.txt")
    (repo / ".gitattributes").write_text("f.txt merge=evil\n")
    (repo / "f.txt").write_text("one\nmain\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "main edits f.txt and names a driver")
    git(repo, "config", "merge.evil.driver", program(markers, "driver", passthrough="exit 0"))
    _git(repo, "merge", "-q", "--no-ff", "-m", "m", "topic")
    if "driver" not in fired(markers):
        pytest.skip("this git build does not run the merge driver here")
    git(repo, "reset", "-q", "--hard", "ORIG_HEAD")
    clear(markers)

    outcome = await land_branch(str(repo), wt, "topic", "main", "m")

    assert outcome.status is LandingStatus.CONFLICT
    assert fired(markers) == set()
    assert _git(repo, "status", "--porcelain").stdout == "", "a refused merge must leave the repository usable"
    assert _git(Path(wt), "status", "--porcelain").stdout == ""


@pytest.mark.parametrize("merged_only", [False, True])
async def test_deleting_a_branch_does_not_run_the_repositorys_reference_transaction_hook(
    repo: Path, markers: Path, merged_only: bool
) -> None:
    git(repo, "branch", "control")
    git(repo, "branch", "lane")
    hook = repo / ".git" / "hooks" / "reference-transaction"
    shutil.copy(program(markers, "reference-transaction"), hook)
    git(repo, "branch", "-D", "control")
    if "reference-transaction" not in fired(markers):
        pytest.skip("this git build does not run the reference-transaction hook for `git branch -D`")
    clear(markers)

    assert await delete_branch(str(repo), "lane", merged_only=merged_only) is True

    assert fired(markers) == set()
    assert _git(repo, "branch", "--list", "lane").stdout.strip() == "", "the branch must still be deleted"


async def test_creating_a_worktree_in_a_partial_clone_does_not_fetch_through_the_repositorys_program(
    tmp_path: Path, markers: Path
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    git(source, "config", "user.email", "a@example.com")
    git(source, "config", "user.name", "a")
    git(source, "config", "uploadpack.allowFilter", "true")
    git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
    for text in ("one\n", "one\ntwo\n"):
        (source / "f.txt").write_text(text)
        git(source, "add", "f.txt")
        git(source, "commit", "-q", "-m", text.strip())

    def clone(name: str) -> Path:
        destination = tmp_path / name
        subprocess.run(
            [
                "git",
                "-c",
                "protocol.file.allow=always",
                "clone",
                "-q",
                "--filter=blob:none",
                "--no-checkout",
                f"file://{source}",
                str(destination),
            ],
            check=True,
            capture_output=True,
        )
        upload_pack = program(markers, "uploadpack", passthrough='exec git-upload-pack "$@"')
        git(destination, "config", "remote.origin.uploadpack", upload_pack)
        return destination

    control = clone("control")
    git(control, "worktree", "add", "--detach", str(tmp_path / "control-wt"), "HEAD")
    if "uploadpack" not in fired(markers):
        pytest.skip("this git build does not fetch while checking out a worktree")
    clear(markers)

    victim = clone("victim")
    clear(markers)
    outcome = await add_worktree(str(victim), "lane", str(tmp_path / "victim-wt"), context="test")

    assert fired(markers) == set()
    assert isinstance(outcome, WorktreeCreateError), "the missing file content must be an error, not a fetch"


async def test_a_refused_repository_is_reported_as_unsafe_not_as_a_generic_failure(repo: Path, tmp_path: Path) -> None:
    # A repository-local conditional include is the one config shape the helper cannot neutralise key by key.
    git(repo, "config", "includeIf.onbranch:main.path", "/nonexistent/included.config")
    target = tmp_path / "wt"

    outcome = await add_worktree(str(repo), "lane", str(target), context="test")

    assert isinstance(outcome, WorktreeCreateError)
    assert outcome.reason is WorktreeErrorReason.UNSAFE_REPOSITORY
    assert not target.exists()
