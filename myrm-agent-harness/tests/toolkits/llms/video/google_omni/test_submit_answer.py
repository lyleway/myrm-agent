"""How the Google Gemini Omni provider reads the answer of the create call.

[POS]
The job taken from a finished interaction, the file name read from the video address, one defined outcome for every
documented interaction status, the refusals Google writes into a finished answer, and the reason of an HTTP error.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import httpx
import pytest

from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import UpstreamRefusedError
from tests.toolkits.llms.video.google_omni import docs
from tests.toolkits.llms.video.google_omni.support import ok, submit

if TYPE_CHECKING:
    import respx

_ENDED_WITHOUT_VIDEO = {"failed", "cancelled", "incomplete"}


class TestFinishedInteraction:
    async def test_a_finished_interaction_names_the_file_the_poll_reads(self, router: respx.MockRouter) -> None:
        job = await submit(router, ok(docs.completed_interaction()))

        assert job.job_id == docs.SAMPLE_INTERACTION_ID
        assert dict(job.context) == {"file": f"files/{docs.SAMPLE_FILE_ID}", "model": "gemini-omni-1.2-flash"}

    @pytest.mark.parametrize(
        ("uri", "file"),
        [
            (docs.SAMPLE_VIDEO_URI, "files/mwbiec5quubp"),
            (f"{docs.API_ROOT}/files/abc-123", "files/abc-123"),
            (f"{docs.API_ROOT}/files/a:download", "files/a"),
            (f"{docs.API_ROOT}/files/{'a' * 40}", f"files/{'a' * 40}"),
            ("https://other.example.com/v1beta/files/stolen:download?alt=media", "files/stolen"),
            ("files/relative-name", "files/relative-name"),
        ],
    )
    async def test_the_file_name_is_read_from_the_video_address(
        self, router: respx.MockRouter, uri: str, file: str
    ) -> None:
        content: list[dict[str, object]] = [{"type": "video", "uri": uri}]

        job = await submit(router, ok(docs.completed_interaction(content)))

        assert job.context["file"] == file

    @pytest.mark.parametrize(
        "block",
        [
            {"type": "video", "data": "AAAA", "mime_type": "video/mp4"},
            {"type": "video", "uri": "https://www.youtube.com/watch?v=9hE5-98ZeCg"},
            {"type": "video", "uri": f"{docs.API_ROOT}/files/{'a' * 41}"},
            {"type": "video", "uri": f"{docs.API_ROOT}/files/-lead"},
            {"type": "video", "uri": f"{docs.API_ROOT}/files/trail-"},
            {"type": "video", "uri": f"{docs.API_ROOT}/files/UPPER"},
            {"type": "video", "uri": f"{docs.API_ROOT}/files/Upper"},
            {"type": "video", "uri": f"{docs.API_ROOT}/files/lowerUpper"},
            {"type": "video", "uri": f"{docs.API_ROOT}/files/"},
            {"type": "video", "uri": 7},
        ],
    )
    async def test_a_video_without_a_file_address_is_not_accepted_as_a_job(
        self, router: respx.MockRouter, block: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError, match=docs.SAMPLE_INTERACTION_ID):
            await submit(router, ok(docs.completed_interaction([block])))

    async def test_an_answer_that_is_not_a_json_object_is_not_a_job(self, router: respx.MockRouter) -> None:
        with pytest.raises(ValueError, match="JSON object"):
            await submit(router, ok([docs.completed_interaction()]))


class TestInteractionStatus:
    @pytest.mark.parametrize("status", docs.OFFICIAL_INTERACTION_STATUSES)
    async def test_every_documented_status_has_one_outcome(self, router: respx.MockRouter, status: str) -> None:
        answer = ok(docs.completed_interaction(status=status))

        if status == "completed":
            assert (await submit(router, answer)).job_id == docs.SAMPLE_INTERACTION_ID
        elif status in _ENDED_WITHOUT_VIDEO:
            with pytest.raises(UpstreamRefusedError, match=status):
                await submit(router, answer)
        else:
            with pytest.raises(RuntimeError, match=f"{docs.SAMPLE_INTERACTION_ID}.*{status}") as raised:
                await submit(router, answer)
            assert not isinstance(raised.value, UpstreamRefusedError)

    async def test_an_interaction_that_failed_says_why(self, router: respx.MockRouter) -> None:
        body = docs.completed_interaction([], status="failed")
        body["errors"] = [{"code": "test-error-code", "message": "The prompt was blocked."}]

        with pytest.raises(UpstreamRefusedError, match=re.escape("The prompt was blocked.")):
            await submit(router, ok(body))

    async def test_a_finished_interaction_without_a_video_carries_what_the_model_wrote(
        self, router: respx.MockRouter
    ) -> None:
        text: list[dict[str, object]] = [{"type": "text", "text": "I can't create that video."}]

        with pytest.raises(UpstreamRefusedError, match=re.escape("I can't create that video.")):
            await submit(router, ok(docs.completed_interaction(text)))


class TestHttpErrors:
    @pytest.mark.parametrize(
        ("body", "reason"),
        [
            (docs.openapi_error("API key not valid."), "API key not valid."),
            (docs.status_error(403, "Gemini Omni needs a paid project."), "Gemini Omni needs a paid project."),
            ({"error": "invalid request"}, "invalid request"),
            ({"unexpected": True}, "Bad Request"),
        ],
    )
    async def test_the_reason_google_gives_is_part_of_the_error(
        self, router: respx.MockRouter, body: dict[str, object], reason: str
    ) -> None:
        with pytest.raises(httpx.HTTPStatusError, match=re.escape(reason)) as raised:
            await submit(router, httpx.Response(400, json=body))

        assert raised.value.response.status_code == 400

    async def test_an_answer_that_is_not_json_falls_back_to_the_status_phrase(self, router: respx.MockRouter) -> None:
        with pytest.raises(httpx.HTTPStatusError, match="HTTP 502: Bad Gateway"):
            await submit(router, httpx.Response(502, content=b"<html>bad gateway</html>"))

    async def test_a_long_reason_is_cut(self, router: respx.MockRouter) -> None:
        with pytest.raises(httpx.HTTPStatusError) as raised:
            await submit(router, httpx.Response(400, json=docs.openapi_error("x" * 5000)))

        assert len(str(raised.value)) < 400
