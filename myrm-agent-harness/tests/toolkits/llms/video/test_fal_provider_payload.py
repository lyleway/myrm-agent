"""Tests for how the FAL.ai provider builds the queue request (T2V, keyframes, continuation).

[POS]
Unit tests for FalVideoProvider request payloads; the queue is a scripted client and every run completes normally.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from myrm_agent_harness.toolkits.llms.video.providers.fal_provider import FalVideoProvider
from tests.toolkits.llms.video.fal_support import CLIENT as _CLIENT
from tests.toolkits.llms.video.fal_support import SECURE_GET as _SECURE_GET
from tests.toolkits.llms.video.fal_support import cfg as _cfg
from tests.toolkits.llms.video.fal_support import response as _response


class TestFalVideoProviderPayload:
    @pytest.mark.asyncio
    async def test_generate_t2v_flow(self) -> None:
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"fake-video-payload"

        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={
                    "request_id": "req-123",
                    "status_url": "https://queue.fal.run/fal-ai/flux-3-video/requests/req-123/status",
                    "response_url": "https://queue.fal.run/fal-ai/flux-3-video/requests/req-123",
                },
            )
        )
        # Polling status returns COMPLETED
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/output.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate(
                "Cinematic space drone shot",
                _cfg(),
                duration_seconds=5,
                aspect_ratio="16:9",
            )

        assert mock_client.post.awaited
        assert len(output.assets) == 1
        assert output.assets[0].data == fake_video_bytes
        assert output.assets[0].mime_type == "video/mp4"

    @pytest.mark.asyncio
    async def test_generate_keyframes_mode(self) -> None:
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"keyframes-video"

        posted_payloads: list[dict[str, object]] = []

        async def _fake_post(url: str, json: dict[str, object]) -> httpx.Response:
            posted_payloads.append(json)
            return _response(
                200,
                json={
                    "request_id": "req-kf",
                    "status_url": "https://queue.fal.run/status/req-kf",
                    "response_url": "https://queue.fal.run/res/req-kf",
                },
            )

        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=_fake_post)
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/kf-output.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        img_a = b"\x89PNG\r\n\x1a\nfake-start-frame"
        img_b = b"\x89PNG\r\n\x1a\nfake-end-frame"

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate(
                "Smooth transition between keyframes",
                _cfg(),
                reference_images=[img_a, img_b],
            )

        assert len(posted_payloads) == 1
        assert posted_payloads[0].get("mode") == "keyframes"
        assert "image_url" in posted_payloads[0]
        assert "end_image_url" in posted_payloads[0]
        assert len(output.assets) == 1
        assert output.assets[0].data == fake_video_bytes

    @pytest.mark.asyncio
    async def test_generate_continuation_mode(self) -> None:
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"continued-video"

        posted_payloads: list[dict[str, object]] = []

        async def _fake_post(url: str, json: dict[str, object]) -> httpx.Response:
            posted_payloads.append(json)
            return _response(
                200,
                json={
                    "request_id": "req-cont",
                    "status_url": "https://queue.fal.run/status/req-cont",
                    "response_url": "https://queue.fal.run/res/req-cont",
                },
            )

        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=_fake_post)
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/cont-output.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        ref_video = b"\x00\x00\x00\x18ftypmp42" + b"previous-clip"

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate(
                "Continue following the spaceship flying into the storm",
                _cfg(),
                reference_videos=[ref_video],
            )

        assert len(posted_payloads) == 1
        assert posted_payloads[0].get("continuation") is True
        assert "video_url" in posted_payloads[0]
        assert len(output.assets) == 1
        assert output.assets[0].data == fake_video_bytes

    @pytest.mark.asyncio
    async def test_generate_continuation_prefers_remote_video_url(self) -> None:
        """Remote source URLs must be passed directly to avoid 413 Payload Too Large."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"continued-remote-video"

        posted_payloads: list[dict[str, object]] = []

        async def _fake_post(url: str, json: dict[str, object]) -> httpx.Response:
            posted_payloads.append(json)
            return _response(
                200,
                json={
                    "request_id": "req-remote-cont",
                    "status_url": "https://queue.fal.run/status/req-remote-cont",
                    "response_url": "https://queue.fal.run/res/req-remote-cont",
                },
            )

        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=_fake_post)
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/cont-output.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        remote_url = "https://cdn.fal.media/uploads/clip_part1.mp4"
        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate(
                "Continue clip without re-encoding to base64",
                _cfg(),
                reference_videos=[b"raw-local-bytes"],
                extra_params={"_video_source_urls": [remote_url]},
            )

        assert len(posted_payloads) == 1
        payload = posted_payloads[0]
        assert payload.get("continuation") is True
        # Critical assertion: must use the remote URL directly, NOT data URI
        assert payload.get("video_url") == remote_url
        assert len(output.assets) == 1

    @pytest.mark.asyncio
    async def test_generate_explicit_mode_override(self) -> None:
        """Explicit mode in extra_params must not be overridden by implicit keyframes heuristic."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"custom-mode-video"

        posted_payloads: list[dict[str, object]] = []

        async def _fake_post(url: str, json: dict[str, object]) -> httpx.Response:
            posted_payloads.append(json)
            return _response(
                200,
                json={
                    "request_id": "req-mode-override",
                    "status_url": "https://queue.fal.run/status/req-mode-override",
                    "response_url": "https://queue.fal.run/res/req-mode-override",
                },
            )

        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=_fake_post)
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/mode-output.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            await provider.generate(
                "Multi-image reference video with explicit mode",
                _cfg(),
                reference_images=[b"img1", b"img2"],
                extra_params={"mode": "multi_reference"},
            )

        assert len(posted_payloads) == 1
        assert posted_payloads[0].get("mode") == "multi_reference"

    @pytest.mark.asyncio
    async def test_generate_continuation_via_parent_request_id(self) -> None:
        """Continuation via parent_request_id must pass parent_request_id and require zero byte uploads."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"continued-video"

        posted_payloads: list[dict[str, object]] = []

        async def _fake_post(url: str, json: dict[str, object]) -> httpx.Response:
            posted_payloads.append(json)
            return _response(
                200,
                json={
                    "request_id": "req-cont-parent",
                    "status_url": "https://queue.fal.run/status/req-cont-parent",
                    "response_url": "https://queue.fal.run/res/req-cont-parent",
                },
            )

        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=_fake_post)
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/cont-parent.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate(
                "Continue seamless action from parent clip",
                _cfg(),
                extra_params={"parent_request_id": "fal-parent-req-001"},
            )

        assert len(posted_payloads) == 1
        payload = posted_payloads[0]
        assert payload.get("continuation") is True
        assert payload.get("parent_request_id") == "fal-parent-req-001"
        assert "video_url" not in payload
        assert len(output.assets) == 1

    @pytest.mark.asyncio
    async def test_generate_continuation_large_video_payload_error(self) -> None:
        """Local reference video exceeding 5MB must raise ValueError to prevent HTTP 413."""
        provider = FalVideoProvider()
        oversized_bytes = b"0" * (6 * 1024 * 1024)  # 6MB

        with pytest.raises(ValueError, match="exceeds 5242880 bytes limit"):
            await provider.generate(
                "Oversized video continuation",
                _cfg(),
                reference_videos=[oversized_bytes],
            )

    @pytest.mark.asyncio
    async def test_generate_explicit_mode_i2v_no_end_image(self) -> None:
        """When generation_mode is explicitly i2v, multiple images must not trigger keyframes end_image_url."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"i2v-multi-img"

        posted_payloads: list[dict[str, object]] = []

        async def _fake_post(url: str, json: dict[str, object]) -> httpx.Response:
            posted_payloads.append(json)
            return _response(
                200,
                json={
                    "request_id": "req-i2v",
                    "status_url": "https://queue.fal.run/status/req-i2v",
                    "response_url": "https://queue.fal.run/res/req-i2v",
                },
            )

        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=_fake_post)
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/i2v.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            await provider.generate(
                "Animate character with 2 reference images without keyframe interpolation",
                _cfg(),
                reference_images=[b"char-front", b"char-side"],
                extra_params={"generation_mode": "i2v"},
            )

        assert len(posted_payloads) == 1
        payload = posted_payloads[0]
        assert "image_url" in payload
        # Critical assertion: must NOT include end_image_url or mode=keyframes
        assert "end_image_url" not in payload
        assert payload.get("mode") != "keyframes"

    @pytest.mark.asyncio
    async def test_generate_remote_video_url_from_source_urls(self) -> None:
        """When _video_source_urls is provided in extra_params, it should extract first URL for continuation."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42fake-cont"

        posted_payloads: list[dict[str, object]] = []

        async def _fake_post(url: str, json: dict[str, object]) -> httpx.Response:
            posted_payloads.append(json)
            return _response(200, json={"video": {"url": "https://media.fal.run/out.mp4"}})

        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=_fake_post)
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
        ):
            output = await provider.generate(
                "continue video",
                _cfg(),
                extra_params={"_video_source_urls": ["https://storage.example.com/input.mp4"]},
            )

        assert len(output.assets) == 1
        assert len(posted_payloads) == 1
        assert posted_payloads[0]["video_url"] == "https://storage.example.com/input.mp4"
        assert posted_payloads[0]["continuation"] is True

    @pytest.mark.asyncio
    async def test_generate_continuation_direct_http_url(self) -> None:
        """When reference_video is an already-hosted HTTP(S) URL, it should be passed directly without Base64 encoding."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42http-pass"
        hosted_url = "https://cdn.example.com/assets/clip_1.mp4"

        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={
                    "status_url": "https://queue.fal.run/status/req-http-cont",
                    "response_url": "https://queue.fal.run/res/req-http-cont",
                },
            )
        )
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/video_next.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate(
                "continue scene",
                _cfg(),
                reference_videos=[hosted_url.encode("utf-8")],
            )

        assert len(output.assets) == 1
        assert output.assets[0].data == fake_video_bytes
        # Verify the payload video_url passed directly as hosted_url
        call_kwargs = mock_client.post.call_args[1]
        assert call_kwargs["json"]["video_url"] == hosted_url
        assert call_kwargs["json"]["continuation"] is True
