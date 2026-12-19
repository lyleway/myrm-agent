"""Tests for the FAL.ai provider's queue addressing, upstream cancel and credential scope.

[POS]
Unit tests for FalVideoProvider: queue URLs follow the vendor's owner/app scheme, an abort cancels the queued request
through the vendor's cancel URL exactly once, and the queue credential never reaches the download host.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.llms.video.models import ProviderJob
from myrm_agent_harness.toolkits.llms.video.providers.fal_provider import FalVideoProvider
from tests.toolkits.llms.video.fal_support import CLIENT as _CLIENT
from tests.toolkits.llms.video.fal_support import SECURE_GET as _SECURE_GET
from tests.toolkits.llms.video.fal_support import cfg as _cfg
from tests.toolkits.llms.video.fal_support import response as _response

_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"queue-video"
_CANCEL_URL = "https://queue.fal.run/fal-ai/flux-3-video/requests/req-1/cancel"


def _queue(*, submit_json: dict[str, object], status: str = "IN_QUEUE") -> MagicMock:
    client = MagicMock()
    client.post = AsyncMock(return_value=_response(200, json=submit_json))
    client.get = AsyncMock(return_value=_response(200, json={"status": status}))
    client.put = AsyncMock(return_value=_response(200, json={"status": "CANCELLATION_REQUESTED"}))
    client.aclose = AsyncMock()
    return client


async def _abort_once(provider: FalVideoProvider, ready: Callable[[], bool]) -> None:
    """Run a generation, abort it as soon as ``ready()`` holds, and wait for the abort to finish."""
    task = asyncio.create_task(provider.generate("p", _cfg(poll_interval_seconds=0.005, max_poll_attempts=10_000)))
    while not ready():
        await asyncio.sleep(0.005)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


class TestFalQueueAddressing:
    @pytest.mark.asyncio
    async def test_queue_urls_address_the_app_not_the_full_model_path(self) -> None:
        """FAL scopes status, result and cancel URLs to owner/app: a model path with more segments is cut to two."""
        provider = FalVideoProvider()
        client = _queue(submit_json={"request_id": "req-9"}, status="COMPLETED")
        client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/out.mp4"}}),
            ]
        )

        with (
            patch(_CLIENT, return_value=client),
            patch(_SECURE_GET, AsyncMock(return_value=_response(200, content=_MP4))),
        ):
            await provider.generate("p", _cfg(), model="fal-ai/kling-video/v1.6/pro")

        assert client.post.await_args.args[0] == "https://queue.fal.run/fal-ai/kling-video/v1.6/pro"
        assert [call.args[0] for call in client.get.await_args_list] == [
            "https://queue.fal.run/fal-ai/kling-video/requests/req-9/status",
            "https://queue.fal.run/fal-ai/kling-video/requests/req-9",
        ]

    @pytest.mark.asyncio
    async def test_the_urls_in_the_submit_answer_are_used_as_given(self) -> None:
        provider = FalVideoProvider()
        client = _queue(
            submit_json={
                "request_id": "req-1",
                "status_url": "https://queue.fal.run/custom/status-1",
                "response_url": "https://queue.fal.run/custom/result-1",
            }
        )
        client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/out.mp4"}}),
            ]
        )

        with (
            patch(_CLIENT, return_value=client),
            patch(_SECURE_GET, AsyncMock(return_value=_response(200, content=_MP4))),
        ):
            await provider.generate("p", _cfg())

        assert [call.args[0] for call in client.get.await_args_list] == [
            "https://queue.fal.run/custom/status-1",
            "https://queue.fal.run/custom/result-1",
        ]


class TestFalCancel:
    @pytest.mark.asyncio
    async def test_an_abort_cancels_the_request_through_the_cancel_url_of_the_submit_answer(self) -> None:
        provider = FalVideoProvider()
        client = _queue(
            submit_json={
                "request_id": "req-1",
                "status_url": "https://queue.fal.run/fal-ai/flux-3-video/requests/req-1/status",
                "response_url": "https://queue.fal.run/fal-ai/flux-3-video/requests/req-1",
                "cancel_url": _CANCEL_URL,
            }
        )

        with patch(_CLIENT, return_value=client):
            await _abort_once(provider, lambda: client.get.await_count >= 2)

        assert [call.args[0] for call in client.put.await_args_list] == [_CANCEL_URL]
        assert client.post.await_count == 1
        client.aclose.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_an_abort_derives_the_documented_cancel_url_when_the_answer_has_none(self) -> None:
        provider = FalVideoProvider()
        client = _queue(submit_json={"request_id": "req-1"})

        with patch(_CLIENT, return_value=client):
            await _abort_once(provider, lambda: client.get.await_count >= 2)

        assert [call.args[0] for call in client.put.await_args_list] == [_CANCEL_URL]

    @pytest.mark.asyncio
    async def test_an_abort_while_downloading_does_not_cancel_the_finished_request(self) -> None:
        provider = FalVideoProvider()
        client = _queue(submit_json={"request_id": "req-1"}, status="COMPLETED")
        client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/out.mp4"}}),
            ]
        )

        async def _stalled_download(*_args: object, **_kwargs: object) -> object:
            await asyncio.sleep(3600)

        download = AsyncMock(side_effect=_stalled_download)
        with patch(_CLIENT, return_value=client), patch(_SECURE_GET, download):
            await _abort_once(provider, lambda: download.await_count >= 1)

        client.put.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_synchronous_answer_has_nothing_to_cancel(self) -> None:
        provider = FalVideoProvider()
        client = _queue(submit_json={})
        job = ProviderJob("", {"model": "fal-ai/flux-3-video", "result_video_url": "https://media.fal.run/x.mp4"})

        assert await provider.cancel(client, job, _cfg()) is False

        client.put.assert_not_called()


class TestFalCredentialScope:
    @pytest.mark.asyncio
    async def test_the_queue_credential_is_never_sent_to_the_download_host(self) -> None:
        provider = FalVideoProvider()
        client = _queue(submit_json={"request_id": "req-1"})
        client.get = AsyncMock(
            side_effect=[
                _response(200, json={"status": "COMPLETED"}),
                _response(200, json={"video": {"url": "https://media.fal.run/out.mp4"}}),
            ]
        )
        built: dict[str, object] = {}

        def _build_client(**kwargs: object) -> MagicMock:
            built.update(kwargs)
            return client

        download = AsyncMock(return_value=_response(200, content=_MP4))
        with patch(_CLIENT, side_effect=_build_client), patch(_SECURE_GET, download):
            await provider.generate("p", _cfg())

        headers = built["headers"]
        assert isinstance(headers, dict)
        assert headers["Authorization"] == "Key test-fal-key"
        assert download.await_args is not None
        assert download.await_args.kwargs["headers"] is None
