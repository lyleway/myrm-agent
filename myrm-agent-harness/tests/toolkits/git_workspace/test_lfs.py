"""LFS attribute detection before pushing: never push pointer commits silently when hooks are off.

[INPUT]
- toolkits.git_workspace.lfs::tracks_lfs (POS: scans tracked ``.gitattributes`` and ``info/attributes``)
- toolkits.git_workspace.delivery::push_branch (POS: rejects LFS repositories before opening the network)

[OUTPUT]
- Real ``git`` tests covering the six attribute layouts (none, root, nested, comment-only, near-miss,
  ``info/attributes``), plus linked worktrees, untracked attributes, symlinked attributes, and a push refused before
  ``run_git_network`` is called.

[POS]
Behaviour tests for ``lfs`` and the LFS pre-push gate in ``delivery``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.git_workspace import DeliveryError, DeliveryFailure, add_worktree, push_branch
from myrm_agent_harness.toolkits.git_workspace import delivery as delivery_module
from myrm_agent_harness.toolkits.git_workspace.lfs import tracks_lfs
from tests.support.git_probe import git


def _commit_attr(repo: Path, rel: str, content: str) -> None:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(repo, "add", rel)
    git(repo, "commit", "-q", "-m", f"add {rel}")


async def test_no_attributes_is_not_lfs(repo: Path) -> None:
    assert await tracks_lfs(str(repo)) is False


async def test_root_gitattributes_with_filter_lfs(repo: Path) -> None:
    _commit_attr(repo, ".gitattributes", "*.bin filter=lfs diff=lfs merge=lfs -text\n")

    assert await tracks_lfs(str(repo)) is True


async def test_nested_gitattributes_with_filter_lfs(repo: Path) -> None:
    _commit_attr(repo, "assets/models/.gitattributes", "*.safetensors filter=lfs\n")

    assert await tracks_lfs(str(repo)) is True


async def test_comment_only_gitattributes_is_not_lfs(repo: Path) -> None:
    _commit_attr(repo, ".gitattributes", "# *.bin filter=lfs diff=lfs\n  # filter=lfs\n")

    assert await tracks_lfs(str(repo)) is False


@pytest.mark.parametrize(
    "content",
    [
        "*.bin filter=lfs-custom diff=lfs\n",
        "*.bin myfilter=lfs\n",
        "*.bin filter=lfstext\n",
    ],
)
async def test_near_miss_filter_tokens_are_not_lfs(repo: Path, content: str) -> None:
    _commit_attr(repo, ".gitattributes", content)

    assert await tracks_lfs(str(repo)) is False


async def test_info_attributes_with_filter_lfs(repo: Path) -> None:
    info = repo / ".git" / "info" / "attributes"
    info.parent.mkdir(parents=True, exist_ok=True)
    info.write_text("*.zip filter=lfs\n", encoding="utf-8")

    assert await tracks_lfs(str(repo)) is True


async def test_info_attributes_is_detected_from_a_linked_worktree(repo: Path, tmp_path: Path) -> None:
    info = repo / ".git" / "info" / "attributes"
    info.parent.mkdir(parents=True, exist_ok=True)
    info.write_text("*.tar filter=lfs\n", encoding="utf-8")
    wt = await add_worktree(str(repo), "topic", str(tmp_path / "wt"), context="test")
    assert isinstance(wt, str)

    assert await tracks_lfs(wt) is True


async def test_untracked_gitattributes_is_ignored(repo: Path) -> None:
    (repo / ".gitattributes").write_text("*.bin filter=lfs\n", encoding="utf-8")

    assert await tracks_lfs(str(repo)) is False


async def test_symlinked_gitattributes_is_not_followed(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.attr"
    outside.write_text("*.bin filter=lfs\n", encoding="utf-8")
    (repo / ".gitattributes").symlink_to(outside)
    git(repo, "add", ".gitattributes")
    git(repo, "commit", "-q", "-m", "symlink attr")

    assert await tracks_lfs(str(repo)) is False


async def test_push_branch_rejects_lfs_on_any_branch_before_network(
    repo: Path, bare_remote: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _commit_attr(repo, ".gitattributes", "*.bin filter=lfs\n")
    git(repo, "checkout", "-q", "-b", "other")
    git(repo, "remote", "add", "origin", str(bare_remote))

    async def never_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("network must not be opened for an LFS repository")

    monkeypatch.setattr(delivery_module, "run_git_network", never_network)

    with pytest.raises(DeliveryError) as raised:
        await push_branch(str(repo))

    assert raised.value.reason is DeliveryFailure.LFS_UNSUPPORTED


async def test_single_long_line_past_byte_cap_is_bounded(repo: Path) -> None:
    padding = "a" * (1024 * 1024 + 64)
    _commit_attr(repo, ".gitattributes", f"{padding} filter=lfs\n")

    assert await tracks_lfs(str(repo)) is False
