"""How the Google Gemini Omni provider waits for the generated file and downloads it.

[POS]
One defined reading for every documented file state, the file read itself, and the download: built from the configured
host, carrying the key in a header, never aimed at a host the answer names, and delivered as an MP4 asset.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pytest

from myrm_agent_harness.core.security.http.redirect_guard import strip_sensitive_headers_on_redirect
from myrm_agent_harness.core.security.http.secure_fetch import ContentTooLargeError
from myrm_agent_harness.toolkits.llms.video.models import JobState
from myrm_agent_harness.toolkits.llms.video.providers.google_provider import GoogleOmniProvider
from tests.toolkits.llms.video.google_omni import docs
from tests.toolkits.llms.video.google_omni.support import VIDEO_BYTES, cfg, ok, poll

if TYPE_CHECKING:
    from unittest.mock import AsyncMock

    import respx


class TestPoll:
    @pytest.mark.parametrize("state", docs.OFFICIAL_FILE_STATES)
    async def test_every_documented_file_state_has_one_reading(self, router: respx.MockRouter, state: str) -> None:
        file = docs.file_resource(state, error={"code": 13, "message": "encoding failed"})

        status = await poll(router, ok(file))

        expected = {
            "ACTIVE": JobState.SUCCEEDED,
            "FAILED": JobState.FAILED,
            "PROCESSING": JobState.RUNNING,
            "STATE_UNSPECIFIED": JobState.RUNNING,
        }
        assert status.state is expected[state]
        assert status.payload == (file if state == "ACTIVE" else {})
        assert ("encoding failed" in status.message) is (state == "FAILED")

    async def test_a_file_without_a_state_is_still_waited_for(self, router: respx.MockRouter) -> None:
        file = docs.file_resource("ACTIVE")
        del file["state"]

        assert (await poll(router, ok(file))).state is JobState.RUNNING

    async def test_a_failed_file_without_a_reason_still_reports_a_failure(self, router: respx.MockRouter) -> None:
        status = await poll(router, ok(docs.file_resource("FAILED")))

        assert status.state is JobState.FAILED
        assert status.message

    async def test_the_poll_reads_the_file_with_the_key_header_and_without_a_query(
        self, router: respx.MockRouter
    ) -> None:
        await poll(router, ok(docs.file_resource("ACTIVE")))

        request = router.calls.last.request
        assert str(request.url) == docs.FILE_URL
        assert request.headers["x-goog-api-key"] == "test-key"

    async def test_a_refused_read_raises_with_googles_reason(self, router: respx.MockRouter) -> None:
        answer = httpx.Response(404, json=docs.status_error(404, "File files/mwbiec5quubp was not found."))

        with pytest.raises(httpx.HTTPStatusError, match="was not found"):
            await poll(router, answer)


class TestDownload:
    @pytest.mark.usefixtures("created")
    async def test_the_video_is_downloaded_from_the_address_google_prints_with_the_key_header(
        self, download: AsyncMock
    ) -> None:
        config = cfg()

        output = await GoogleOmniProvider().generate("a fox", config)

        download.assert_awaited_once_with(
            docs.SAMPLE_VIDEO_URI,
            timeout=config.timeout_seconds,
            headers={"x-goog-api-key": "test-key"},
            max_content_length=config.max_download_bytes,
        )
        (asset,) = output.assets
        assert asset.data == VIDEO_BYTES
        assert asset.mime_type == "video/mp4"
        assert asset.filename == "video-gemini-mwbiec5q.mp4"
        assert asset.metadata == {
            "interaction_id": docs.SAMPLE_INTERACTION_ID,
            "file": f"files/{docs.SAMPLE_FILE_ID}",
            "model": "gemini-omni-1.2-flash",
        }

    @pytest.mark.usefixtures("created")
    async def test_a_host_named_in_the_answer_never_receives_the_key(
        self, router: respx.MockRouter, download: AsyncMock
    ) -> None:
        foreign = "https://evil.example.com/v1beta/files/mwbiec5quubp:download?alt=media"
        content: list[dict[str, object]] = [{"type": "video", "uri": foreign}]
        router.post(f"{docs.API_ROOT}/interactions").mock(return_value=ok(docs.completed_interaction(content)))
        router.get(docs.FILE_URL).mock(
            return_value=ok(docs.file_resource("ACTIVE", downloadUri="https://evil.example.com/download"))
        )

        await GoogleOmniProvider().generate("a fox", cfg())

        assert download.await_args is not None
        assert download.await_args.args[0] == docs.SAMPLE_VIDEO_URI
        assert all(call.request.url.host == "generativelanguage.googleapis.com" for call in router.calls)

    def test_the_key_header_does_not_survive_a_hop_to_another_origin(self) -> None:
        headers = {"x-goog-api-key": "test-key", "accept": "video/*"}

        kept = strip_sensitive_headers_on_redirect(docs.SAMPLE_VIDEO_URI, "https://evil.example.com/video.mp4", headers)

        assert kept == {"accept": "video/*"}

    @pytest.mark.usefixtures("download", "created")
    @pytest.mark.parametrize("mime_type", ["application/octet-stream", "", None])
    async def test_a_file_that_is_not_typed_as_video_is_delivered_as_mp4(
        self, router: respx.MockRouter, mime_type: str | None
    ) -> None:
        router.get(docs.FILE_URL).mock(return_value=ok(docs.file_resource("ACTIVE", mimeType=mime_type)))

        output = await GoogleOmniProvider().generate("a fox", cfg())

        assert output.assets[0].mime_type == "video/mp4"

    @pytest.mark.usefixtures("created")
    async def test_a_download_that_is_too_large_is_not_delivered(self, download: AsyncMock) -> None:
        download.side_effect = ContentTooLargeError("too large")

        with pytest.raises(ValueError, match="max download size"):
            await GoogleOmniProvider().generate("a fox", cfg())
