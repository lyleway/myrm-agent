from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessage
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser.session.vision_verifier import VisionVerifier
from myrm_agent_harness.toolkits.browser.utils.page_screenshot import ScreenshotUnavailableError


@pytest.fixture
def mock_page() -> Page:
    page = AsyncMock(spec=Page)
    page.screenshot.return_value = b"fake_new_screenshot_data"
    page.locator.return_value = MagicMock()
    return page


@pytest.fixture
def mock_llm() -> AsyncMock:
    llm = AsyncMock()
    # Return a valid JSON response
    llm.ainvoke.return_value = AIMessage(content="SCORE: 5\nREASON: The goal was achieved successfully.")
    return llm


@pytest.mark.asyncio
async def test_vision_verifier_no_llm(mock_page: Page):
    """Test behavior when no LLM is configured (graceful degradation)."""
    verifier = VisionVerifier(llm=None)

    # Mock FastComparator to simulate a visual change so it proceeds to Layer 3
    verifier._comparator.compare = MagicMock(return_value=MagicMock(similarity=0.5))

    success, msg = await verifier.verify_action(
        page=mock_page, baseline_screenshot=b"fake_baseline", verify_goal="Check if button exists"
    )

    assert success is True
    assert "Vision verification skipped" in msg


@pytest.mark.asyncio
@pytest.mark.parametrize("with_model", [True, False])
async def test_vision_verifier_near_identical_screen_is_inconclusive_not_failed(
    mock_page: Page, mock_llm: AsyncMock, with_model: bool
):
    """The dHash misses small changes: the agent is told the action is unconfirmed and to snapshot, never that it failed.

    The model is not paid for either way: the funnel ends at this layer.
    """
    verifier = VisionVerifier(llm=mock_llm if with_model else None)
    verifier._comparator.compare = MagicMock(return_value=MagicMock(similarity=0.995))

    success, msg = await verifier.verify_action(
        page=mock_page, baseline_screenshot=b"fake_baseline", verify_goal="Check if button exists"
    )

    assert success is False
    assert "inconclusive" in msg
    assert "fresh snapshot" in msg
    assert "failed" not in msg
    mock_llm.ainvoke.assert_not_called()


@pytest.mark.asyncio
async def test_vision_verifier_success(mock_page: Page, mock_llm: AsyncMock):
    """Test full 3-layer funnel success."""
    verifier = VisionVerifier(llm=mock_llm)

    # Mock FastComparator to simulate a visual change
    verifier._comparator.compare = MagicMock(return_value=MagicMock(similarity=0.5))

    success, msg = await verifier.verify_action(
        page=mock_page, baseline_screenshot=b"fake_baseline", verify_goal="Check if button exists"
    )

    assert success is True
    assert "Score 5/5" in msg
    assert "The goal was achieved successfully" in msg
    mock_llm.ainvoke.assert_called_once()


@pytest.mark.asyncio
async def test_vision_verifier_llm_failure(mock_page: Page, mock_llm: AsyncMock):
    """Test Vision LLM returning a low score."""
    mock_llm.ainvoke.return_value = AIMessage(content="SCORE: 3\nREASON: The button is not visible.")
    verifier = VisionVerifier(llm=mock_llm)

    verifier._comparator.compare = MagicMock(return_value=MagicMock(similarity=0.5))

    success, msg = await verifier.verify_action(
        page=mock_page, baseline_screenshot=b"fake_baseline", verify_goal="Check if button exists"
    )

    assert success is False
    assert "Score 3/5" in msg
    assert "The button is not visible" in msg


@pytest.mark.asyncio
async def test_vision_verifier_invalid_format(mock_page: Page, mock_llm: AsyncMock):
    """Test Vision LLM returning invalid format."""
    mock_llm.ainvoke.return_value = AIMessage(content="I cannot see the image")
    verifier = VisionVerifier(llm=mock_llm)

    verifier._comparator.compare = MagicMock(return_value=MagicMock(similarity=0.5))

    success, msg = await verifier.verify_action(
        page=mock_page, baseline_screenshot=b"fake_baseline", verify_goal="Check if button exists"
    )

    assert success is False
    assert "Score 1/5" in msg


@pytest.mark.asyncio
async def test_vision_verifier_screenshot_refused(
    mock_page: Page, mock_llm: AsyncMock, monkeypatch: pytest.MonkeyPatch
):
    """A page that gives no new screenshot in time ends the verification with the reason; no model is asked."""
    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.browser.session.vision_verifier.capture_page_screenshot",
        AsyncMock(side_effect=ScreenshotUnavailableError("page busy")),
    )
    verifier = VisionVerifier(llm=mock_llm)

    success, msg = await verifier.verify_action(
        page=mock_page, baseline_screenshot=b"fake_baseline", verify_goal="Check if button exists"
    )

    assert success is False
    assert "Could not take new screenshot" in msg
    assert "page busy" in msg
    mock_llm.ainvoke.assert_not_called()


@pytest.mark.asyncio
async def test_vision_verifier_comparator_error_falls_back_to_llm(mock_page: Page, mock_llm: AsyncMock):
    """A dHash comparison that cannot run is skipped: the Vision LLM still judges the screenshot."""
    verifier = VisionVerifier(llm=mock_llm)
    verifier._comparator.compare = MagicMock(side_effect=ValueError("undecodable image"))

    success, msg = await verifier.verify_action(
        page=mock_page, baseline_screenshot=b"fake_baseline", verify_goal="Check if button exists"
    )

    assert success is True
    assert "Score 5/5" in msg
    mock_llm.ainvoke.assert_called_once()


@pytest.mark.asyncio
async def test_vision_verifier_llm_call_error(mock_page: Page, mock_llm: AsyncMock):
    """A Vision LLM that raises is reported as a failed verification, not propagated."""
    mock_llm.ainvoke.side_effect = RuntimeError("quota exceeded")
    verifier = VisionVerifier(llm=mock_llm)
    verifier._comparator.compare = MagicMock(return_value=MagicMock(similarity=0.5))

    success, msg = await verifier.verify_action(
        page=mock_page, baseline_screenshot=b"fake_baseline", verify_goal="Check if button exists"
    )

    assert success is False
    assert "Layer 3 Error" in msg
    assert "quota exceeded" in msg
