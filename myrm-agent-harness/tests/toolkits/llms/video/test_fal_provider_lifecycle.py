"""Tests for the FAL.ai provider's job lifecycle: submit, poll, retrieve, download and cancel.

[POS]
Unit tests for FalVideoProvider hooks and failure handling; the queue is a scripted client.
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


class TestFalVideoProviderLifecycle:
    @pytest.mark.asyncio
    async def test_generate_direct_sync_response(self) -> None:
        """When FAL queue API returns direct video url without status_url, it should download directly."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"direct-sync"

        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={"video": {"url": "https://media.fal.run/direct-output.mp4"}},
            )
        )
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
        ):
            output = await provider.generate("direct sync prompt", _cfg(), enable_audio=True)

        assert len(output.assets) == 1
        assert output.assets[0].data == fake_video_bytes

    @pytest.mark.asyncio
    async def test_generate_polling_failure_raises(self) -> None:
        """When polling status returns FAILED, RuntimeError must be raised with error details."""
        provider = FalVideoProvider()

        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={"request_id": "req-fail", "status_url": "https://queue.fal.run/req-fail/status"},
            )
        )
        mock_client.get = AsyncMock(
            return_value=_response(
                200,
                json={"status": "FAILED", "error": "GPU cluster out of memory"},
            )
        )
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            patch("asyncio.sleep", AsyncMock()),
            pytest.raises(RuntimeError, match="FAL video generation failed: GPU cluster out of memory"),
        ):
            await provider.generate("failure prompt", _cfg())

    @pytest.mark.asyncio
    async def test_generate_content_too_large_raises(self) -> None:
        """When secure_get raises ContentTooLargeError, RuntimeError must be raised gracefully."""
        from myrm_agent_harness.core.security.http.secure_fetch import ContentTooLargeError

        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={"video": {"url": "https://media.fal.run/huge-video.mp4"}},
            )
        )
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            patch(
                _SECURE_GET,
                AsyncMock(side_effect=ContentTooLargeError("Video asset exceeds max download limit")),
            ),
            pytest.raises(ValueError, match="exceeds max download size"),
        ):
            await provider.generate("huge video prompt", _cfg())

    @pytest.mark.asyncio
    async def test_generate_submit_failure_raises(self) -> None:
        """A refused submission raises a status error carrying the response text and is not sent again."""
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=_response(400, text="Bad Request: invalid aspect ratio"))
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            pytest.raises(httpx.HTTPStatusError, match="FAL submission failed \\(400\\): Bad Request"),
        ):
            await provider.generate("test prompt", _cfg(max_retries=3))

        assert mock_client.post.await_count == 1

    @pytest.mark.asyncio
    async def test_generate_sync_download_http_error_raises(self) -> None:
        """A refused download of the synchronous answer's video raises a status error and is not repeated."""
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={"video": {"url": "https://media.fal.run/broken.mp4"}},
            )
        )
        mock_client.aclose = AsyncMock()

        bad_dl_resp = _response(404, text="Not Found")
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=bad_dl_resp)),
            pytest.raises(httpx.HTTPStatusError, match=r"Failed to download video from .* HTTP 404"),
        ):
            await provider.generate("test prompt", _cfg())

    @pytest.mark.asyncio
    async def test_generate_sync_unrecognized_response_raises(self) -> None:
        """When sync response contains neither status_url nor video, RuntimeError must be raised."""
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=_response(200, json={"unexpected": "payload"}))
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            pytest.raises(RuntimeError, match="FAL returned unrecognized response"),
        ):
            await provider.generate("test prompt", _cfg())

    @pytest.mark.asyncio
    async def test_generate_poll_timeout_raises(self) -> None:
        """A request still running when the poll budget is spent ends the wait without submitting a second one."""
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={"request_id": "req-timeout", "status_url": "https://queue.fal.run/status/req-timeout"},
            )
        )
        # Always return IN_PROGRESS
        mock_client.get = AsyncMock(return_value=_response(200, json={"status": "IN_PROGRESS"}))
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            patch("asyncio.sleep", AsyncMock()),
            pytest.raises(TimeoutError, match="req-timeout did not finish in time"),
        ):
            await provider.generate("test prompt", _cfg(max_poll_attempts=3))

        assert mock_client.get.await_count == 3
        assert mock_client.post.await_count == 1

    @pytest.mark.asyncio
    async def test_generate_async_content_too_large_raises(self) -> None:
        """When secure_get raises ContentTooLargeError in async polling branch, ValueError must be raised."""
        from myrm_agent_harness.core.security.http.secure_fetch import ContentTooLargeError

        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={
                    "status_url": "https://queue.fal.run/status/req-large",
                    "response_url": "https://queue.fal.run/res/req-large",
                },
            )
        )
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/large.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            patch(
                _SECURE_GET,
                AsyncMock(side_effect=ContentTooLargeError("Asset too large")),
            ),
            patch("asyncio.sleep", AsyncMock()),
            pytest.raises(ValueError, match="exceeds max download size"),
        ):
            await provider.generate("large video prompt", _cfg())

    @pytest.mark.asyncio
    async def test_generate_fallback_status_url_from_request_id(self) -> None:
        """When status_url and response_url are omitted in submit response, construct from request_id."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42req-id-flow"

        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=_response(200, json={"request_id": "req-fallback-123"}))
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/fallback.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate("fallback prompt", _cfg())

        assert len(output.assets) == 1
        assert output.assets[0].data == fake_video_bytes

    @pytest.mark.asyncio
    async def test_generate_poll_retry_on_non_200_status(self) -> None:
        """When polling status_url returns transient 502 then 200 COMPLETED, it should succeed."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42transient-ok"

        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={
                    "status_url": "https://queue.fal.run/status/req-retry",
                    "response_url": "https://queue.fal.run/res/req-retry",
                },
            )
        )
        mock_client.get = AsyncMock(
            side_effect=[
                _response(502, text="Bad Gateway"),
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/video.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        fake_resp = _response(200, content=fake_video_bytes)
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=fake_resp)),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate("test prompt", _cfg())

        assert len(output.assets) == 1
        assert output.assets[0].data == fake_video_bytes

    @pytest.mark.asyncio
    async def test_generate_fetch_result_transient_failure_is_read_again(self) -> None:
        """A result read that fails with a 5xx is read again on the same request; nothing is submitted twice."""
        provider = FalVideoProvider()
        fake_video_bytes = b"\x00\x00\x00\x18ftypmp42result-retry"
        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={
                    "request_id": "req-res-retry",
                    "status_url": "https://queue.fal.run/status/req-res-retry",
                    "response_url": "https://queue.fal.run/res/req-res-retry",
                },
            )
        )
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(500, text="Internal storage fetch error"),
                _response(200, json={"video": {"url": "https://media.fal.run/retry.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=_response(200, content=fake_video_bytes))),
            patch("asyncio.sleep", AsyncMock()),
        ):
            output = await provider.generate("test prompt", _cfg())

        assert output.assets[0].data == fake_video_bytes
        assert mock_client.post.await_count == 1
        assert [call.args[0] for call in mock_client.get.await_args_list] == [
            "https://queue.fal.run/status/req-res-retry",
            "https://queue.fal.run/res/req-res-retry",
            "https://queue.fal.run/res/req-res-retry",
        ]

    @pytest.mark.asyncio
    async def test_generate_fetch_result_refused_raises(self) -> None:
        """A result read the queue refuses fails at once with a status error instead of being read again."""
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={
                    "status_url": "https://queue.fal.run/status/req-res-fail",
                    "response_url": "https://queue.fal.run/res/req-res-fail",
                },
            )
        )
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(404, text="request not found"),
            ]
        )
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            patch("asyncio.sleep", AsyncMock()),
            pytest.raises(httpx.HTTPStatusError),
        ):
            await provider.generate("test prompt", _cfg())

        assert mock_client.get.await_count == 2

    @pytest.mark.asyncio
    async def test_generate_result_missing_video_url_raises(self) -> None:
        """When final result is missing video.url, RuntimeError must be raised."""
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={
                    "status_url": "https://queue.fal.run/status/req-no-url",
                    "response_url": "https://queue.fal.run/res/req-no-url",
                },
            )
        )
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        with (
            patch(_CLIENT, return_value=mock_client),
            patch("asyncio.sleep", AsyncMock()),
            pytest.raises(RuntimeError, match="FAL result missing video url"),
        ):
            await provider.generate("test prompt", _cfg())

    @pytest.mark.asyncio
    async def test_generate_async_download_http_error_raises(self) -> None:
        """A refused download of the finished video raises a status error and is not repeated."""
        provider = FalVideoProvider()
        mock_client = MagicMock()
        mock_client.post = AsyncMock(
            return_value=_response(
                200,
                json={
                    "status_url": "https://queue.fal.run/status/req-dl-fail",
                    "response_url": "https://queue.fal.run/res/req-dl-fail",
                },
            )
        )
        mock_client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/video.mp4"}}),
            ]
        )
        mock_client.aclose = AsyncMock()

        bad_dl_resp = _response(403, text="Forbidden")
        with (
            patch(_CLIENT, return_value=mock_client),
            patch(_SECURE_GET, AsyncMock(return_value=bad_dl_resp)),
            patch("asyncio.sleep", AsyncMock()),
            pytest.raises(httpx.HTTPStatusError, match=r"Failed to download video from .* HTTP 403"),
        ):
            await provider.generate("test prompt", _cfg())
