"""The startup sweep removes the retired state files from the state root and nothing else.

The state root is redirected into ``tmp_path`` and ``HOME`` points at a decoy home, so the test never touches a real
state root. A decoy left in the home default root shows that the sweep stays inside the resolver's root.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.startup import retired_state

RETIRED_NAMES = ("domain_metrics.json", "site_experience.json")


@pytest.fixture
def state_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    root = tmp_path / "state-root"
    root.mkdir()
    home = tmp_path / "home"
    (home / ".myrm").mkdir(parents=True)
    monkeypatch.setattr(retired_state, "resolve_workspace_state_dir", lambda: root)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return root


def test_retired_files_in_the_state_root_are_removed_and_other_files_are_kept(state_root: Path) -> None:
    for name in RETIRED_NAMES:
        (state_root / name).write_text("{}")
    (state_root / "memory.db").write_bytes(b"kept")

    assert retired_state.sweep_retired_state_files() == 2

    assert [path.name for path in state_root.iterdir()] == ["memory.db"]


def test_retired_files_outside_the_state_root_are_left_alone(state_root: Path, tmp_path: Path) -> None:
    decoy = tmp_path / "home" / ".myrm" / "domain_metrics.json"
    decoy.write_text("{}")

    assert retired_state.sweep_retired_state_files() == 0
    assert decoy.exists()


def test_a_file_that_cannot_be_removed_does_not_stop_the_sweep_of_the_others(state_root: Path) -> None:
    (state_root / "domain_metrics.json").mkdir()  # unlink fails on a directory, so the sweep must move on
    (state_root / "site_experience.json").write_text("{}")

    assert retired_state.sweep_retired_state_files() == 1
    assert [path.name for path in state_root.iterdir()] == ["domain_metrics.json"]


def test_a_second_sweep_finds_nothing_left_to_remove(state_root: Path) -> None:
    for name in RETIRED_NAMES:
        (state_root / name).write_text("{}")
    retired_state.sweep_retired_state_files()

    assert retired_state.sweep_retired_state_files() == 0


def test_an_absent_state_root_is_a_no_op(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(retired_state, "resolve_workspace_state_dir", lambda: tmp_path / "missing")

    assert retired_state.sweep_retired_state_files() == 0
