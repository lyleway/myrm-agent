"""Unit tests for BrowserSession's page inspection and screenshot comparison."""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from myrm_agent_harness.toolkits.browser.session import BrowserSession
from tests.toolkits.browser._browser_session_fakes import _MINIMAL_JPEG_B64


@pytest.mark.asyncio
async def test_compare_screenshots_fast(browser_session: BrowserSession) -> None:
    """Test fast screenshot comparison (dHash)."""
    await browser_session.new_tab()
    baseline = _MINIMAL_JPEG_B64
    result = await browser_session.compare_screenshots(baseline, strategy="fast")

    assert hasattr(result, "similarity")
    assert hasattr(result, "is_significant_change")
    assert hasattr(result, "algorithm")
    assert result.algorithm == "dhash"
    assert hasattr(result, "hamming_distance")
    assert 0 <= result.similarity <= 1.0


@pytest.mark.asyncio
@pytest.mark.skip(
    reason="AccurateComparator requires real browser context with new_page support, covered in unit tests"
)
async def test_compare_screenshots_accurate(browser_session: BrowserSession) -> None:
    """Test accurate screenshot comparison (Canvas API)."""
    await browser_session.new_tab("about:blank")
    baseline = _MINIMAL_JPEG_B64
    result = await browser_session.compare_screenshots(baseline, strategy="accurate")

    assert hasattr(result, "similarity")
    assert hasattr(result, "is_significant_change")
    assert hasattr(result, "algorithm")
    assert result.algorithm == "canvas_pixel"
    assert hasattr(result, "diff_image_b64")
    assert hasattr(result, "mismatch_percentage")
    assert 0 <= result.similarity <= 1.0


@pytest.mark.asyncio
async def test_inspect_basic(browser_session: BrowserSession) -> None:
    """Test inspect returns page structure summary."""
    await browser_session.new_tab()
    result = await browser_session.inspect()

    assert "PAGE STRUCTURE" in result
    assert "Total interactive elements" in result


@pytest.mark.asyncio
async def test_inspect_with_regions(browser_session: BrowserSession) -> None:
    """Test inspect with detected regions."""
    from unittest.mock import patch

    from myrm_agent_harness.toolkits.browser.session.page_analyzer import PageStructure

    await browser_session.new_tab()

    fake_structure = PageStructure(
        page_title="Test Page",
        page_url="https://test.com",
        total_interactive_elements=100,
        detected_regions=[("#main", "main content", 50), ("#sidebar", "sidebar", 20)],
        recommended_selector="#main",
        estimated_savings="60%",
    )

    with patch("myrm_agent_harness.toolkits.browser.session.browser_session.PageAnalyzer") as mock_analyzer_class:
        mock_instance = AsyncMock()
        mock_instance.analyze = AsyncMock(return_value=fake_structure)
        mock_instance.format_report = Mock(
            return_value="=== PAGE STRUCTURE ===\n\nTitle: Test Page\nURL: https://test.com\nTotal interactive elements: 100\n\nMain regions (by element count):\n  - selector: #main\n    type: main content\n    interactive_elements: 50\n  - selector: #sidebar\n    type: sidebar\n    interactive_elements: 20\n\nRECOMMENDATION:\n  Use: browser_snapshot(selector='#main', scope='interactive')\n  Estimated savings: 60%\n  Current cost: ~700 tokens (full page)\n  Optimized cost: ~280 tokens"
        )
        mock_analyzer_class.return_value = mock_instance

        result = await browser_session.inspect()

        assert "#main" in result
        assert "60%" in result
        assert "RECOMMENDATION" in result


@pytest.mark.asyncio
async def test_inspect_small_page_no_recommendation(browser_session: BrowserSession) -> None:
    """Test inspect for small pages returns no recommendation."""
    from unittest.mock import patch

    from myrm_agent_harness.toolkits.browser.session.page_analyzer import PageStructure

    await browser_session.new_tab()

    fake_structure = PageStructure(
        page_title="Small Page",
        page_url="https://small.com",
        total_interactive_elements=30,
        detected_regions=[],
        recommended_selector=None,
        estimated_savings="0%",
    )

    with patch("myrm_agent_harness.toolkits.browser.session.browser_session.PageAnalyzer") as mock_analyzer_class:
        mock_instance = AsyncMock()
        mock_instance.analyze = AsyncMock(return_value=fake_structure)
        mock_instance.format_report = Mock(
            return_value="=== PAGE STRUCTURE ===\n\nTitle: Small Page\nURL: https://small.com\nTotal interactive elements: 30\n\nMain regions: None detected\n\nRECOMMENDATION:\n  Page is small (<50 elements), browser_snapshot() with default params is optimal."
        )
        mock_analyzer_class.return_value = mock_instance

        result = await browser_session.inspect()

        assert "small" in result.lower() or "optimal" in result.lower()
        assert "RECOMMENDATION" in result


@pytest.mark.asyncio
async def test_compare_screenshot_no_args(browser_session: BrowserSession) -> None:
    """Test compare_screenshot without arguments (current vs last)."""
    await browser_session.new_tab()

    await browser_session.extract_screenshot()
    await browser_session.extract_screenshot()

    result = await browser_session.compare_screenshot()
    assert isinstance(result, str)
    assert "similarity" in result.lower() or "Similarity" in result


@pytest.mark.asyncio
async def test_compare_screenshot_no_previous(browser_session: BrowserSession) -> None:
    """Test compare_screenshot raises error when no previous screenshot."""
    await browser_session.new_tab()

    with pytest.raises(RuntimeError, match="No previous screenshot"):
        await browser_session.compare_screenshot()
