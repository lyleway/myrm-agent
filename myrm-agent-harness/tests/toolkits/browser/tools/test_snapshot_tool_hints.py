"""browser_snapshot puts what the model must know ahead of the tree: a pending dialog and canvas content."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from myrm_agent_harness.toolkits.browser.tools.snapshot import create_snapshot_tool

_TREE = '- button "Go" [ref=e1]'
_DIALOG = "Pending dialog: alert 'Saved'"
_VISUAL_FLAG = "VISUAL_CONTENT_DETECTED"


def _session(
    *,
    dialog: str = "",
    dialog_error: Exception | None = None,
    visual: bool | Exception = False,
) -> MagicMock:
    session = MagicMock()
    session.snapshot = AsyncMock(return_value=SimpleNamespace(aria_tree=_TREE))
    if dialog_error is not None:
        session._dialog_manager.format_for_snapshot.side_effect = dialog_error
    else:
        session._dialog_manager.format_for_snapshot.return_value = dialog
    probe = AsyncMock(side_effect=visual) if isinstance(visual, Exception) else AsyncMock(return_value=visual)
    session._extractor.detect_significant_visual_content = probe
    return session


async def _snapshot(session: MagicMock) -> str:
    return str(await create_snapshot_tool(session).ainvoke({}))


async def test_a_page_with_nothing_to_flag_shows_just_the_tree() -> None:
    out = await _snapshot(_session())

    assert _TREE in out
    assert _VISUAL_FLAG not in out
    assert _DIALOG not in out


async def test_a_pending_dialog_comes_before_the_tree() -> None:
    out = await _snapshot(_session(dialog=_DIALOG))

    assert out.index(_DIALOG) < out.index(_TREE)


async def test_a_dialog_manager_that_fails_does_not_cost_the_tree() -> None:
    out = await _snapshot(_session(dialog_error=RuntimeError("dialog state unavailable")))

    assert _TREE in out


async def test_canvas_content_is_flagged_ahead_of_the_tree() -> None:
    out = await _snapshot(_session(visual=True))

    assert out.index(_VISUAL_FLAG) < out.index(_TREE)


async def test_a_visual_probe_that_fails_does_not_cost_the_tree() -> None:
    out = await _snapshot(_session(visual=RuntimeError("page closed")))

    assert _TREE in out
    assert _VISUAL_FLAG not in out
