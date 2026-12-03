"""Unit tests for Extractor.extract_media."""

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


class TestExtractMedia:
    """Test suite for Extractor.extract_media."""

    async def test_basic_images_extraction(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test extracting basic image URLs."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [
                    {"url": "https://example.com/hero.jpg", "w": 1920, "h": 1080, "alt": "Hero image"},
                    {"url": "https://example.com/product.png", "w": 800, "h": 600, "alt": "Product"},
                ],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        result = await extractor.extract_media()

        assert "## Images (2 found)" in result
        assert "https://example.com/hero.jpg" in result
        assert "1920x1080" in result
        assert 'alt="Hero image"' in result
        assert "https://example.com/product.png" in result

    async def test_videos_extraction(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test extracting video URLs with posters."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [],
                "videos": [
                    {"url": "https://example.com/demo.mp4", "poster": "https://example.com/thumb.jpg"},
                    {"url": "https://youtube.com/embed/abc123", "poster": None},
                ],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        result = await extractor.extract_media()

        assert "## Videos (2 found)" in result
        assert "https://example.com/demo.mp4" in result
        assert "[poster: https://example.com/thumb.jpg]" in result
        assert "https://youtube.com/embed/abc123" in result

    async def test_audio_extraction(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test extracting audio URLs."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [],
                "videos": [],
                "audios": [{"url": "https://example.com/podcast.mp3"}],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        result = await extractor.extract_media()

        assert "## Audio (1 found)" in result
        assert "https://example.com/podcast.mp3" in result

    async def test_meta_images_extraction(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test extracting OG and Twitter meta images."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [],
                "videos": [],
                "audios": [],
                "metaImages": [
                    {"property": "og:image", "url": "https://example.com/share.jpg"},
                    {"property": "twitter:image", "url": "https://example.com/card.jpg"},
                ],
            }
        )
        mock_page.frames = [mock_frame]

        result = await extractor.extract_media()

        assert "## Meta Images" in result
        assert "og:image: https://example.com/share.jpg" in result
        assert "twitter:image: https://example.com/card.jpg" in result

    async def test_no_media_found(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test returns appropriate message when no media found."""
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

        result = await extractor.extract_media()

        assert result == "No media resources found on this page."

    async def test_multi_frame_media(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test media extraction aggregates across multiple frames."""
        frame0 = MagicMock()
        frame0.evaluate = AsyncMock(
            return_value={
                "images": [{"url": "https://main.com/img1.jpg", "w": 400, "h": 300, "alt": ""}],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        frame1 = MagicMock()
        frame1.evaluate = AsyncMock(
            return_value={
                "images": [{"url": "https://iframe.com/img2.jpg", "w": 200, "h": 200, "alt": ""}],
                "videos": [{"url": "https://iframe.com/video.mp4", "poster": None}],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [frame0, frame1]

        result = await extractor.extract_media()

        assert "https://main.com/img1.jpg" in result
        assert "https://iframe.com/img2.jpg" in result
        assert "https://iframe.com/video.mp4" in result

    async def test_frame_error_resilience(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test that a failing frame does not prevent media extraction from other frames."""
        frame0 = MagicMock()
        frame0.evaluate = AsyncMock(
            return_value={
                "images": [{"url": "https://ok.com/img.jpg", "w": None, "h": None, "alt": ""}],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        frame1 = MagicMock()
        frame1.evaluate = AsyncMock(side_effect=RuntimeError("Frame detached"))
        mock_page.frames = [frame0, frame1]

        result = await extractor.extract_media()

        assert "https://ok.com/img.jpg" in result

    async def test_max_images_cap(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test that max_images parameter limits output."""
        images = [{"url": f"https://example.com/img{i}.jpg", "w": 100, "h": 100, "alt": ""} for i in range(100)]
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": images,
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        result = await extractor.extract_media(max_images=5)

        assert "## Images (5 found)" in result
        assert "https://example.com/img0.jpg" in result
        assert "https://example.com/img4.jpg" in result
        assert "https://example.com/img5.jpg" not in result

    async def test_selector_passed_to_js(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test that selector parameter is passed to the JS evaluation."""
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

        await extractor.extract_media(selector=".gallery")

        call_args = mock_frame.evaluate.call_args
        assert call_args[0][1]["selector"] == ".gallery"

    async def test_output_truncation_on_large_result(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test that very large output is truncated to prevent context overflow."""
        images = [
            {
                "url": f"https://example.com/{'x' * 200}/img{i}.jpg",
                "w": 1920,
                "h": 1080,
                "alt": f"Long alt text {'y' * 50}",
            }
            for i in range(50)
        ]
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": images,
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        result = await extractor.extract_media()

        assert len(result) <= 8100
        if len(result) > 8000:
            assert "truncated" in result

    async def test_mixed_media_types(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test extraction with all media types present."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [{"url": "https://example.com/photo.jpg", "w": 640, "h": 480, "alt": "Photo"}],
                "videos": [{"url": "https://example.com/clip.mp4", "poster": "https://example.com/poster.jpg"}],
                "audios": [{"url": "https://example.com/song.mp3"}],
                "metaImages": [{"property": "og:image", "url": "https://example.com/og.jpg"}],
            }
        )
        mock_page.frames = [mock_frame]

        result = await extractor.extract_media()

        assert "## Images (1 found)" in result
        assert "## Videos (1 found)" in result
        assert "## Audio (1 found)" in result
        assert "## Meta Images" in result
        assert "https://example.com/photo.jpg" in result
        assert "https://example.com/clip.mp4" in result
        assert "https://example.com/song.mp3" in result
        assert "og:image: https://example.com/og.jpg" in result

    async def test_image_without_dimensions(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test that images without width/height still appear without dimension info."""
        mock_frame = MagicMock()
        mock_frame.evaluate = AsyncMock(
            return_value={
                "images": [{"url": "https://example.com/lazy.jpg", "w": None, "h": None, "alt": "Lazy loaded"}],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [mock_frame]

        result = await extractor.extract_media()

        assert "https://example.com/lazy.jpg" in result
        assert 'alt="Lazy loaded"' in result
        assert "Nonex" not in result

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

    async def test_cross_frame_deduplication(self, extractor: Extractor, mock_page: MagicMock) -> None:
        """Test that duplicate URLs across frames are deduplicated."""
        frame0 = MagicMock()
        frame0.evaluate = AsyncMock(
            return_value={
                "images": [{"url": "https://shared.com/hero.jpg", "w": 800, "h": 600, "alt": "Hero"}],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        frame1 = MagicMock()
        frame1.evaluate = AsyncMock(
            return_value={
                "images": [
                    {"url": "https://shared.com/hero.jpg", "w": 800, "h": 600, "alt": "Hero Dupe"},
                    {"url": "https://unique.com/frame1.jpg", "w": 200, "h": 200, "alt": ""},
                ],
                "videos": [],
                "audios": [],
                "metaImages": [],
            }
        )
        mock_page.frames = [frame0, frame1]

        result = await extractor.extract_media()

        assert result.count("https://shared.com/hero.jpg") == 1
        assert "https://unique.com/frame1.jpg" in result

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
