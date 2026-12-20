"""Where the live E2E helpers look for the monorepo's ``scripts/dev``, the home of ``isolated_runtime``.

A worktree of the inner repo sits next to the monorepo, not in it, so the directory above the worktree says nothing about
where the monorepo is; the ``.git`` file of the worktree does. Without the monorepo's ``scripts/dev`` the helpers cannot
read the isolated-runtime registry, take the backend for a shared one and skip the live tests that need an isolated one.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support.bash_compressor_e2e import _dev_script_dirs


@pytest.fixture(autouse=True)
def _nothing_declared(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MYRM_MONOREPO_ROOT", raising=False)


def _tree_with_git_file(root: Path, git_dir: str) -> Path:
    root.mkdir(parents=True)
    (root / ".git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")
    return root


def test_a_worktree_beside_the_monorepo_finds_the_scripts_of_the_monorepo(tmp_path: Path) -> None:
    monorepo = tmp_path / "open-perplexity"
    git_dir = f"{monorepo}/.git/modules/myrm-agent/worktrees/task"
    worktree = _tree_with_git_file(tmp_path / "open-perplexity-wt" / "task", git_dir)

    assert _dev_script_dirs(worktree) == [
        worktree / "scripts" / "dev",
        worktree.parent / "scripts" / "dev",
        monorepo / "scripts" / "dev",
    ]


def test_the_inner_repo_inside_the_monorepo_finds_the_scripts_of_the_monorepo(tmp_path: Path) -> None:
    monorepo = tmp_path / "open-perplexity"
    inner = _tree_with_git_file(monorepo / "myrm-agent", "../.git/modules/myrm-agent")

    assert monorepo.resolve() / "scripts" / "dev" in _dev_script_dirs(inner)


def test_a_declared_monorepo_wins_over_what_the_git_file_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    worktree = _tree_with_git_file(tmp_path / "task", f"{tmp_path}/elsewhere/.git/modules/myrm-agent/worktrees/task")
    monkeypatch.setenv("MYRM_MONOREPO_ROOT", str(tmp_path / "declared"))

    assert _dev_script_dirs(worktree)[-1] == tmp_path / "declared" / "scripts" / "dev"


def test_a_tree_that_names_no_monorepo_knows_only_itself_and_its_parent(tmp_path: Path) -> None:
    tree = tmp_path / "task"
    tree.mkdir()

    assert _dev_script_dirs(tree) == [tree / "scripts" / "dev", tmp_path / "scripts" / "dev"]
