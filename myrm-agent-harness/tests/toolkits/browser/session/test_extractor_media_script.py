"""Unit tests for the script Extractor.extract_media runs in every frame."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.session.extractor import Extractor


@pytest.fixture
def mock_page() -> MagicMock:
    """A page whose frames each test scripts."""
    return MagicMock()


@pytest.fixture
def extractor(mock_page: MagicMock) -> Extractor:
    """Create an Extractor instance with a mock page."""
    return Extractor(mock_page)


class TestExtractMediaScript:
    """Test suite for the script text Extractor.extract_media sends to each frame."""

    async def test_js_script_handles_lazy_loading(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Verify JS script includes data-src and data-lazy-src for lazy-loaded images."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        await extractor.extract_media()

        js_script = mock_frame.evaluate.call_args[0][0]
        assert "data-src" in js_script
        assert "data-lazy-src" in js_script
        assert "data-original" in js_script
        assert "srcset" in js_script

    async def test_js_script_filters_decorative_elements(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Verify JS script filters out icons, logos, and tiny images."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        await extractor.extract_media()

        js_script = mock_frame.evaluate.call_args[0][0]
        assert "icon" in js_script
        assert "logo" in js_script
        assert "favicon" in js_script
        assert "sprite" in js_script
        assert "50" in js_script  # size threshold

    async def test_js_script_handles_iframe_embeds(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Verify JS script detects YouTube/Vimeo iframe embeds as videos."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        await extractor.extract_media()

        js_script = mock_frame.evaluate.call_args[0][0]
        assert "iframe" in js_script
        assert "youtube" in js_script
        assert "vimeo" in js_script

    async def test_js_script_handles_data_srcset(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Verify JS script includes data-srcset for lazysizes library support."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        await extractor.extract_media()

        js_script = mock_frame.evaluate.call_args[0][0]
        assert "data-srcset" in js_script

    async def test_js_script_has_wildcard_lazy_scan(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Verify JS script contains findLazySrc wildcard data-*src* fallback."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        await extractor.extract_media()

        js_script = mock_frame.evaluate.call_args[0][0]
        assert "findLazySrc" in js_script
        assert "data-.*src" in js_script
