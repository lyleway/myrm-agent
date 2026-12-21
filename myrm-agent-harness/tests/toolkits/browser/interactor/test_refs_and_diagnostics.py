"""Interactor ref handling: the table, ref resolution by the browser's own handle, blocked and vanished refs."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser.exceptions import AriaAcquisitionError, RefBlockedError, RefNotFoundError
from myrm_agent_harness.toolkits.browser.session.interactor import Interactor
from myrm_agent_harness.toolkits.browser.session.ref_metrics import RefNotFoundMetrics
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo, RefReach
from tests.toolkits.browser._interactor_factory import make_interactor

# =============================================================================
# Initialization
# =============================================================================


def test_interactor_starts_with_an_empty_table(mock_page: MagicMock) -> None:
    interactor = Interactor(mock_page, "https://example.test/")

    assert interactor.refs.last_snapshot_url == "https://example.test/"
    assert len(interactor.refs) == 0


def test_the_table_of_the_interactor_holds_what_a_snapshot_merged(
    mock_page: MagicMock, refs_map: dict[str, RefInfo]
) -> None:
    interactor = make_interactor(mock_page, refs_map)

    assert dict(interactor.refs.items()) == refs_map


# =============================================================================
# Metrics and context
# =============================================================================


def test_metrics_empty() -> None:
    metrics = RefNotFoundMetrics()
    assert metrics.failure_rate == 0.0
    assert metrics.recent_failure_rate == 0.0
    assert metrics.top_failed_refs == []
    assert metrics.top_failed_actions == []
    assert metrics.to_dict()["total_failures"] == 0


def test_metrics_caching() -> None:
    metrics = RefNotFoundMetrics()
    metrics.record_interaction(failed=True, ref="e1", action="click")
    assert metrics.top_failed_refs == [("e1", 1)]
    assert metrics.top_failed_actions == [("click", 1)]
    # The second read comes from the cache
    assert metrics.top_failed_refs == [("e1", 1)]
    assert metrics.top_failed_actions == [("click", 1)]


def test_get_context_refs_limit() -> None:
    refs = {f"e{i}": RefInfo(role="link", name=f"L{i}") for i in range(20)}
    interactor = make_interactor(AsyncMock(spec=Page), refs)

    assert len(interactor._get_context_refs(max_total=5)) == 5


def test_metrics_property() -> None:
    assert isinstance(make_interactor(AsyncMock(spec=Page)).metrics, RefNotFoundMetrics)


def test_log_metrics_if_needed() -> None:
    interactor = make_interactor(AsyncMock(spec=Page))
    interactor._metrics.total_interactions = 100
    interactor._metrics.total_failures = 1
    with patch("myrm_agent_harness.toolkits.browser.session.ref_metrics.logger.info") as mock_info:
        interactor._log_metrics_if_needed()
        mock_info.assert_called_once()


# =============================================================================
# Ref resolution
# =============================================================================


@pytest.mark.asyncio
async def test_interact_invalid_action(interactor: Interactor) -> None:
    with pytest.raises(ValueError, match="Invalid action"):
        await interactor.interact("invalid_action", "e0")


@pytest.mark.asyncio
async def test_a_ref_is_resolved_by_the_browsers_own_handle(interactor: Interactor, mock_page: MagicMock) -> None:
    mock_locator = AsyncMock()
    mock_page.locator.return_value = mock_locator

    await interactor.interact("click", "e0")

    mock_page.locator.assert_called_once_with("aria-ref=e0")
    mock_locator.click.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_ref_that_was_never_listed_fails_without_touching_the_page(
    interactor: Interactor, mock_page: MagicMock
) -> None:
    with pytest.raises(RefNotFoundError, match="Ref not found: e999"):
        await interactor.interact("click", "e999")

    mock_page.locator.assert_not_called()


@pytest.mark.asyncio
async def test_a_ref_whose_element_is_gone_fails_and_nothing_else_is_clicked() -> None:
    page = AsyncMock(spec=Page)
    locator = AsyncMock()
    locator.wait_for.side_effect = Exception("Timeout 800ms exceeded")
    page.locator.return_value = locator
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    with pytest.raises(RefNotFoundError, match="Ref not found: e0"):
        await interactor.interact("click", "e0")

    locator.click.assert_not_awaited()
    assert interactor.metrics.total_failures == 1


@pytest.mark.asyncio
async def test_the_presence_check_passes_a_ref_whose_element_exists_and_acts_on_nothing() -> None:
    page = AsyncMock(spec=Page)
    locator = AsyncMock()
    page.locator.return_value = locator
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    await interactor.require_ref_present("e0", "click")

    page.locator.assert_called_once_with("aria-ref=e0")
    locator.wait_for.assert_awaited_once()
    locator.click.assert_not_awaited()
    assert interactor.metrics.total_failures == 0


@pytest.mark.asyncio
async def test_the_presence_check_refuses_a_ref_whose_element_is_gone() -> None:
    page = AsyncMock(spec=Page)
    locator = AsyncMock()
    locator.wait_for.side_effect = Exception("Timeout 800ms exceeded")
    page.locator.return_value = locator
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    with pytest.raises(RefNotFoundError, match="Ref not found: e0"):
        await interactor.require_ref_present("e0", "click")

    assert interactor.metrics.total_failures == 1


@pytest.mark.asyncio
async def test_the_presence_check_refuses_a_ref_that_was_never_listed(interactor: Interactor) -> None:
    with pytest.raises(RefNotFoundError, match="Ref not found: e999"):
        await interactor.require_ref_present("e999", "click")


@pytest.mark.asyncio
async def test_the_presence_check_refuses_a_ref_an_open_layer_covers(mock_page: MagicMock) -> None:
    interactor = make_interactor(mock_page)
    interactor.refs.merge(
        {},
        blocked={"e2": RefInfo(role="link", name="Home")},
        document="test-document",
        reach=None,
        url="https://example.test/",
    )

    with pytest.raises(RefBlockedError, match="dialog or overlay"):
        await interactor.require_ref_present("e2", "click")

    mock_page.locator.assert_not_called()


@pytest.mark.asyncio
async def test_the_presence_check_leaves_a_closed_tab_to_the_interaction_that_follows() -> None:
    page = AsyncMock(spec=Page)
    locator = AsyncMock()
    locator.wait_for.side_effect = Exception("Target page, context or browser has been closed")
    page.locator.return_value = locator
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    await interactor.require_ref_present("e0", "click")

    assert interactor.metrics.total_failures == 0


_RESTORE = "myrm_agent_harness.toolkits.browser.session.interactor.restore_page_refs"
_THREE_REFS = {
    "e1": RefInfo(role="button", name="One"),
    "e2": RefInfo(role="button", name="Two"),
    "f1e3": RefInfo(role="button", name="Three"),
}


def _after_a_snapshot_of_e2_only(page: MagicMock | AsyncMock) -> tuple[Interactor, AsyncMock]:
    """An interactor whose latest snapshot reached e2 only; the locator it resolves is returned too."""
    locator = AsyncMock()
    page.locator.return_value = locator
    interactor = make_interactor(page, _THREE_REFS)
    interactor.refs.merge(
        {"e2": _THREE_REFS["e2"]},
        blocked={},
        document="test-document",
        reach=RefReach(frozenset({"e2"}), top_frame=0),
        url="https://example.test/",
    )
    return interactor, locator


@pytest.mark.asyncio
async def test_a_ref_the_latest_snapshot_left_out_is_brought_back_by_one_page_capture() -> None:
    page = AsyncMock(spec=Page)
    interactor, locator = _after_a_snapshot_of_e2_only(page)
    order: list[str] = []
    locator.wait_for.side_effect = lambda **_: order.append("lookup")

    async def capture_page(_: object) -> None:
        order.append("capture")

    with patch(_RESTORE, side_effect=capture_page) as restore:
        await interactor.interact("click", "e1")
        await interactor.interact("click", "e1")

    assert order == ["capture", "lookup", "lookup"]
    restore.assert_called_once_with(page)
    assert locator.click.await_count == 2


@pytest.mark.asyncio
async def test_a_ref_the_latest_snapshot_reached_needs_no_page_capture() -> None:
    page = AsyncMock(spec=Page)
    interactor, locator = _after_a_snapshot_of_e2_only(page)

    with patch(_RESTORE, new=AsyncMock()) as restore:
        await interactor.interact("click", "e2")

    restore.assert_not_awaited()
    locator.click.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_ref_of_a_frame_is_not_brought_back_because_the_frame_may_have_navigated() -> None:
    page = AsyncMock(spec=Page)
    interactor, locator = _after_a_snapshot_of_e2_only(page)

    with patch(_RESTORE, new=AsyncMock()) as restore:
        await interactor.interact("click", "f1e3")

    restore.assert_not_awaited()
    locator.click.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_page_capture_that_fails_leaves_the_answer_to_the_lookup() -> None:
    page = AsyncMock(spec=Page)
    interactor, locator = _after_a_snapshot_of_e2_only(page)
    locator.wait_for.side_effect = Exception("Timeout 800ms exceeded")

    with (
        patch(_RESTORE, new=AsyncMock(side_effect=AriaAcquisitionError("page closed"))) as restore,
        pytest.raises(RefNotFoundError, match="Ref not found: e1"),
    ):
        await interactor.interact("click", "e1")

    restore.assert_awaited_once()
    assert interactor.refs.needs_page_snapshot("e1")
    locator.click.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_ref_whose_element_the_page_removed_still_fails_after_the_page_capture() -> None:
    page = AsyncMock(spec=Page)
    interactor, locator = _after_a_snapshot_of_e2_only(page)
    locator.wait_for.side_effect = Exception("Timeout 800ms exceeded")

    with patch(_RESTORE, new=AsyncMock()), pytest.raises(RefNotFoundError, match="Ref not found: e1"):
        await interactor.interact("click", "e1")

    locator.click.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_ref_an_open_layer_covers_is_refused_at_once(mock_page: MagicMock) -> None:
    interactor = make_interactor(mock_page, {"e1": RefInfo(role="button", name="Menu")})
    interactor.refs.merge(
        {},
        blocked={"e2": RefInfo(role="link", name="Home")},
        document="test-document",
        reach=None,
        url="https://example.test/",
    )

    with pytest.raises(RefBlockedError, match="dialog or overlay") as raised:
        await interactor.interact("click", "e2")

    assert raised.value.ref == "e2"
    mock_page.locator.assert_not_called()


@pytest.mark.asyncio
async def test_an_action_on_the_page_ends_what_the_last_snapshot_saw_blocked(mock_page: MagicMock) -> None:
    interactor = make_interactor(mock_page, {"e1": RefInfo(role="button", name="Accept")})
    interactor.refs.merge(
        {"e1": RefInfo(role="button", name="Accept")},
        blocked={"e2": RefInfo(role="link", name="Home")},
        document="test-document",
        reach=None,
        url="https://example.test/",
    )
    mock_page.locator.return_value = AsyncMock()

    await interactor.interact("click", "e1")

    assert interactor.refs.blocked("e2") is None
    with pytest.raises(RefNotFoundError):
        await interactor.interact("click", "e2")


@pytest.mark.asyncio
async def test_an_action_succeeds_when_the_post_action_wait_cannot_probe_the_page() -> None:
    page = AsyncMock(spec=Page)
    page.evaluate.side_effect = Exception("error")
    page.locator.return_value = AsyncMock()
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    assert "Clicked" in await interactor.interact("click", "e0")


@pytest.mark.asyncio
async def test_interactor_multiple_refs(mock_page: MagicMock) -> None:
    refs = {
        "e0": RefInfo("button", "Submit"),
        "e1": RefInfo("textbox", "Email"),
        "e2": RefInfo("checkbox", "Terms"),
    }
    interactor = make_interactor(mock_page, refs)
    mock_locator = AsyncMock()
    mock_locator.get_attribute.return_value = "text"

    with patch.object(mock_page, "locator", return_value=mock_locator):
        await interactor.interact("click", "e0")
        await interactor.interact("fill", "e1", "test@example.com")
        await interactor.interact("check", "e2")

    assert mock_locator.click.call_count == 1
    assert mock_locator.fill.call_count == 1
    assert mock_locator.check.call_count == 1


@pytest.mark.asyncio
async def test_a_ref_merged_later_becomes_usable(mock_page: MagicMock, ref_info: RefInfo) -> None:
    interactor = make_interactor(mock_page)

    with pytest.raises(RefNotFoundError, match="Ref not found"):
        await interactor.interact("click", "e0")

    interactor.refs.merge(
        {"e0": ref_info}, blocked={}, document="test-document", reach=None, url="https://example.test/"
    )
    mock_page.locator.return_value = AsyncMock()

    assert "Clicked e0" in await interactor.interact("click", "e0")


@pytest.mark.asyncio
async def test_interactor_unknown_action_coverage(mock_page: MagicMock, ref_info: RefInfo) -> None:
    """An action the dispatcher does not know is answered, not raised (defensive branch)."""
    from myrm_agent_harness.toolkits.browser.session import interactor as interactor_module

    original_actions = interactor_module._VALID_ACTIONS
    interactor_module._VALID_ACTIONS = frozenset(original_actions | {"unknown_action"})

    try:
        test_interactor = make_interactor(mock_page, {"e0": ref_info})
        with patch.object(mock_page, "locator", return_value=AsyncMock()):
            result = await test_interactor.interact("unknown_action", "e0", "")
        assert result == "Unknown action: unknown_action"
    finally:
        interactor_module._VALID_ACTIONS = original_actions
