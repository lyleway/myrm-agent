"""Tests for the effect ledger: the external effects of each restore point, kept in memory and in one JSON file."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.services.checkpoint import snapshot_effects
from app.services.checkpoint.snapshot_effects import SnapshotEffectLedger


def _ledger(tmp_path: Path) -> SnapshotEffectLedger:
    return SnapshotEffectLedger(tmp_path / "snapshot_effects.json")


def test_a_restore_point_nobody_reported_has_no_effects(tmp_path: Path) -> None:
    assert _ledger(tmp_path).get("snap-1") == ()


@pytest.mark.asyncio
async def test_effects_are_kept_in_the_order_they_came_without_repeats(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)

    await ledger.add("snap-1", ["database", "database", "publish"])
    await ledger.add("snap-1", ["publish", "network_mutation"])

    assert ledger.get("snap-1") == ("database", "publish", "network_mutation")
    assert ledger.get("snap-2") == ()


@pytest.mark.asyncio
async def test_the_ledger_is_there_after_a_restart(tmp_path: Path) -> None:
    await _ledger(tmp_path).add("snap-1", ["database"])
    await _ledger(tmp_path).add("snap-2", ["publish"])

    restarted = _ledger(tmp_path)

    assert restarted.get("snap-1") == ("database",)
    assert restarted.get("snap-2") == ("publish",)


@pytest.mark.asyncio
async def test_what_is_known_is_not_written_again(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    await ledger.add("snap-1", ["database"])
    (tmp_path / "snapshot_effects.json").unlink()

    await ledger.add("snap-1", ["database"])
    await ledger.add("snap-1", [])

    assert not (tmp_path / "snapshot_effects.json").exists()


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", '"text"', '{"snap-1": "database"}', '{"snap-1": [1, 2]}'],
    ids=["not-json", "a-list", "a-string", "effects-as-text", "effects-as-numbers"],
)
def test_a_file_that_holds_no_ledger_starts_an_empty_one(tmp_path: Path, content: str) -> None:
    (tmp_path / "snapshot_effects.json").write_text(content)

    assert _ledger(tmp_path).get("snap-1") == ()


def test_a_ledger_file_keeps_the_entries_it_can_read_beside_one_it_cannot(tmp_path: Path) -> None:
    (tmp_path / "snapshot_effects.json").write_text('{"snap-1": ["database"], "snap-2": "publish"}')

    ledger = _ledger(tmp_path)

    assert ledger.get("snap-1") == ("database",)
    assert ledger.get("snap-2") == ()


@pytest.mark.asyncio
async def test_the_oldest_restore_points_are_dropped_beyond_the_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snapshot_effects, "_MAX_ENTRIES", 3)
    ledger = _ledger(tmp_path)

    for index in range(5):
        await ledger.add(f"snap-{index}", ["database"])
    await ledger.add("snap-2", ["publish"])
    await ledger.add("snap-5", ["database"])

    assert [ledger.get(f"snap-{index}") for index in range(6)] == [
        (),
        (),
        ("database", "publish"),
        (),
        ("database",),
        ("database",),
    ]
    assert list(json.loads((tmp_path / "snapshot_effects.json").read_text())) == ["snap-4", "snap-2", "snap-5"]


@pytest.mark.asyncio
async def test_writes_that_overlap_leave_every_entry_in_the_file(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)

    await asyncio.gather(*(ledger.add(f"snap-{index}", ["database"]) for index in range(20)))

    stored = json.loads((tmp_path / "snapshot_effects.json").read_text())
    assert sorted(stored) == sorted(f"snap-{index}" for index in range(20))


@pytest.mark.asyncio
async def test_a_file_that_cannot_be_written_leaves_the_memory_right(tmp_path: Path) -> None:
    """A write failure is logged, never raised: the hook that reports the effect must not fail on it."""
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the ledger's directory should be")
    ledger = SnapshotEffectLedger(blocker / "snapshot_effects.json")

    await ledger.add("snap-1", ["database"])

    assert ledger.get("snap-1") == ("database",)
