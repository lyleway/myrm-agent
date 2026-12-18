"""Tests for FAL.ai video provider metadata, health check and credentials.

[POS]
Unit tests for FalVideoProvider identity, capability declaration, health probe and the missing-key failure.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from myrm_agent_harness.toolkits.llms.video.models import VideoGenerationConfig
from myrm_agent_harness.toolkits.llms.video.providers.fal_provider import FalVideoProvider
from myrm_agent_harness.toolkits.llms.video.providers.registry import get_registry
from tests.toolkits.llms.video.fal_support import CLIENT as _CLIENT
from tests.toolkits.llms.video.fal_support import cfg as _cfg
from tests.toolkits.llms.video.fal_support import response as _response


class TestFalVideoProviderMetadata:
    def test_provider_id_and_registration(self) -> None:
        provider = FalVideoProvider()
        assert provider.provider_id == "fal"
        assert "FLUX.3" in provider.display_name
        assert provider.default_model == "fal-ai/flux-3-video"

        # Check registry lazy load
        reg = get_registry()
        registered = reg.get("fal")
        assert registered is not None
        assert registered.provider_id == "fal"

    def test_capabilities(self) -> None:
        provider = FalVideoProvider()
        caps = provider.capabilities
        assert caps.supports_aspect_ratio is True
        assert caps.supports_audio is True
        assert caps.max_input_images >= 2
        assert caps.max_input_videos >= 1

    def test_supported_models(self) -> None:
        provider = FalVideoProvider()
        model_ids = [m.id for m in provider.supported_models]
        assert "fal-ai/flux-3-video" in model_ids
        assert any("kling" in mid for mid in model_ids)


class TestFalVideoProviderHealthCheck:
    @pytest.mark.asyncio
    async def test_health_check_no_api_key(self) -> None:
        provider = FalVideoProvider()
        cfg = VideoGenerationConfig(provider="fal", model="fal-ai/flux-3-video", api_key=None)
        assert await provider.health_check(cfg) is False

    @pytest.mark.asyncio
    async def test_health_check_success(self) -> None:
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=_response(200, json={"status": "ok"}))
        mock_client.aclose = AsyncMock()

        with patch(_CLIENT, return_value=mock_client):
            assert await provider.health_check(_cfg()) is True

    @pytest.mark.asyncio
    async def test_health_check_failure(self) -> None:
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=_response(401, json={"detail": "Unauthorized"}))
        mock_client.aclose = AsyncMock()

        with patch(_CLIENT, return_value=mock_client):
            assert await provider.health_check(_cfg()) is False

    @pytest.mark.asyncio
    async def test_health_check_exception_handling(self) -> None:
        """When network exception occurs during health_check, it must log and return False."""
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.get = AsyncMock(side_effect=httpx.ConnectError("Connection refused"))
        mock_client.aclose = AsyncMock()

        with patch(_CLIENT, return_value=mock_client):
            healthy = await provider.health_check(_cfg())

        assert healthy is False


class TestFalVideoProviderCredentials:
    @pytest.mark.asyncio
    async def test_generate_requires_api_key(self) -> None:
        provider = FalVideoProvider()
        cfg = VideoGenerationConfig(provider="fal", model="fal-ai/flux-3-video", api_key=None)
        with pytest.raises(ValueError, match="API key is required"):
            await provider.generate("test prompt", cfg)
