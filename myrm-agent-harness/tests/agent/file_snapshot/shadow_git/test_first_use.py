"""Tests for the first use of ShadowGitSnapshotStore: where it lives and what several callers at once make of it.

Covers: the default location of the store, one ``git init --bare`` for callers that arrive together, and no caller
        running git against a repo that another caller is still configuring.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.shadow_git_maintenance import DEFAULT_EXCLUDES
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore, _default_store_path

_CALLERS = 8
_WAIT_S = 30


def test_the_default_store_lives_under_the_data_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYRM_DATA_DIR", "/data/myrm")

    assert _default_store_path() == Path("/data/myrm/file_snapshots")


def test_the_default_store_falls_back_to_the_home_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MYRM_DATA_DIR", raising=False)

    assert _default_store_path() == Path.home() / ".myrm" / "file_snapshots"


@pytest.mark.asyncio
async def test_callers_arriving_together_share_one_git_init(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two ``git init --bare`` runs into one directory fail copying the git templates."""
    init_runs = 0
    real_run_cmd = store._run_cmd

    async def run_cmd(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        nonlocal init_runs
        if args[:3] == ("git", "init", "--bare"):
            init_runs += 1
            await asyncio.sleep(0.05)  # keeps the first initializer in flight while the others arrive
        return await real_run_cmd(*args, env=env, stdin_data=stdin_data)

    monkeypatch.setattr(store, "_run_cmd", run_cmd)

    results = await asyncio.gather(*(store.list_snapshots(str(workspace)) for _ in range(_CALLERS)))

    assert init_runs == 1
    assert results == [[] for _ in range(_CALLERS)]
    assert (store._git_dir / "info" / "exclude").read_text() == DEFAULT_EXCLUDES


@pytest.mark.asyncio
async def test_late_caller_waits_until_the_repo_is_configured(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``HEAD`` exists as soon as ``git init`` returns, long before the repo has its config and excludes."""
    head_exists = asyncio.Event()
    release_initializer = asyncio.Event()
    git_ran_before_configured: list[tuple[str, ...]] = []
    real_run_cmd = store._run_cmd
    exclude_file = store._git_dir / "info" / "exclude"

    def configured() -> bool:
        # `git init` writes its own template exclude file, so only our content marks a finished setup.
        return exclude_file.exists() and exclude_file.read_text() == DEFAULT_EXCLUDES

    async def run_cmd(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        if args[:3] == ("git", "config", "gc.auto"):
            head_exists.set()
            await release_initializer.wait()
        elif args[:2] == ("git", "log") and not configured():
            git_ran_before_configured.append(args)
        return await real_run_cmd(*args, env=env, stdin_data=stdin_data)

    monkeypatch.setattr(store, "_run_cmd", run_cmd)

    async with asyncio.timeout(_WAIT_S):
        first = asyncio.create_task(store.list_snapshots(str(workspace)))
        await head_exists.wait()
        second = asyncio.create_task(store.list_snapshots(str(workspace)))
        await asyncio.sleep(0.05)  # lets the second caller run as far as it can while the first still configures
        release_initializer.set()
        await asyncio.gather(first, second)

    assert git_ran_before_configured == []
