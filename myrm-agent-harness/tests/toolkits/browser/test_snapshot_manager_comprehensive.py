"""SnapshotManager on a scripted capture: optimization tip, diff baseline and notices."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.session.snapshot_manager import SnapshotManager
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo
from myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition import PageCapture

_CAPTURE = "myrm_agent_harness.toolkits.browser.session.snapshot_manager.capture_page_snapshot"


def _capture(tree: str, refs: dict[str, RefInfo], *, truncated: bool = False) -> PageCapture:
    return PageCapture(tree=tree, refs=refs, blocked={}, document="document-1", truncated=truncated)


@pytest.mark.asyncio
async def test_snapshot_with_optimization_tip() -> None:
    """A page with many refs gets a hint on how to ask for less."""
    tree = "\n".join(f'- button "Item {i}" [ref=e{i}]' for i in range(1, 252))
    refs = {f"e{i}": RefInfo(role="button", name=f"Item {i}") for i in range(1, 252)}

    with patch(_CAPTURE, AsyncMock(return_value=_capture(tree, refs))):
        result = await SnapshotManager(MagicMock()).get_snapshot(scope="full", compact=False)

    assert " Optimization tip:" in result.tree
    assert "scope='interactive'" in result.tree or "compact=True" in result.tree
    assert result.meta.ref_count == len(refs)


@pytest.mark.asyncio
async def test_snapshot_manager_diff_output_integration() -> None:
    """With diff on: the first snapshot is the baseline, an unchanged page folds to a notice, a change is a diff."""
    tree_1 = "\n".join(
        f'- button "Action item {i} in current view with detailed description" [ref=e{i}]' for i in range(20)
    )
    refs_1 = {f"e{i}": RefInfo(role="button", name=f"Action item {i}") for i in range(20)}
    capture = AsyncMock(return_value=_capture(tree_1, refs_1))

    with patch(_CAPTURE, capture):
        manager = SnapshotManager(MagicMock())

        res1 = await manager.get_snapshot(diff=True)
        assert res1.is_incremental is False
        assert res1.diff_output is None
        assert res1.is_identical is False

        res2 = await manager.get_snapshot(diff=True)
        assert res2.is_incremental is True
        assert res2.diff_output is not None
        assert res2.is_identical is True
        assert res2.tokens_saved > 0
        assert "--- Snapshot diff ---" in res2.aria_tree
        assert "No DOM changes detected" in res2.aria_tree

        tree_2 = tree_1 + '\n- button "Dynamic Confirm Button" [ref=e99]'
        refs_2 = {**refs_1, "e99": RefInfo(role="button", name="Dynamic Confirm Button")}
        capture.return_value = _capture(tree_2, refs_2)

        res3 = await manager.get_snapshot(diff=True)
        assert res3.is_incremental is True
        assert res3.diff_output is not None
        assert res3.is_identical is False
        assert res3.additions > 0
        assert "Dynamic Confirm Button" in res3.aria_tree
        assert res3.is_fallback_full is False

        manager.reset_diff_baseline()
        res4 = await manager.get_snapshot(diff=True)
        assert res4.is_incremental is False
        assert res4.diff_output is None


@pytest.mark.asyncio
async def test_snapshot_no_optimization_tip() -> None:
    """A small page gets no hint."""
    tree = '- button "Submit" [ref=e1]\n- link "Home" [ref=e2]'
    refs = {"e1": RefInfo(role="button", name="Submit")}

    with patch(_CAPTURE, AsyncMock(return_value=_capture(tree, refs))):
        result = await SnapshotManager(MagicMock()).get_snapshot()

    assert " Optimization tip:" not in result.tree


@pytest.mark.asyncio
async def test_the_capture_carries_the_document_and_the_blocked_refs_to_the_result() -> None:
    blocked = {"e2": RefInfo(role="link", name="Home")}
    capture = PageCapture(
        tree='- dialog [ref=e1]\n- [blocked] link "Home"',
        refs={"e1": RefInfo(role="dialog", name="")},
        blocked=blocked,
        document="document-7",
        truncated=False,
    )

    with patch(_CAPTURE, AsyncMock(return_value=capture)):
        result = await SnapshotManager(MagicMock()).get_snapshot()

    assert result.document == "document-7"
    assert dict(result.blocked) == blocked
