"""Conformance of the six video providers to the job lifecycle contract.

[POS]
Runs the same scenarios against every adapter over its vendor's mounted HTTP exchange: a transient status or download
failure never costs a second paid job, only a submission the service provably never received is sent again, and an
abort cancels the job upstream exactly once where the vendor offers a cancel interface.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from unittest.mock import AsyncMock, patch

import httpx
import pytest

respx = pytest.importorskip("respx")

from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import UpstreamRefusedError
from tests.toolkits.llms.video.provider_wires import VIDEO_BYTES, VIDEO_URL, WIRES, Wire

_DOWNLOAD = "myrm_agent_harness.toolkits.llms.video.providers._download.secure_get"
_CANCELLING = tuple(wire for wire in WIRES if wire.cancels)
_SILENT = tuple(wire for wire in WIRES if not wire.cancels)


def _video_response(status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code, content=VIDEO_BYTES, request=httpx.Request("GET", VIDEO_URL))


@pytest.fixture(params=WIRES, ids=lambda wire: wire.name)
def wire(request: pytest.FixtureRequest) -> Wire:
    return request.param


@pytest.fixture(params=_CANCELLING, ids=lambda wire: wire.name)
def cancelling_wire(request: pytest.FixtureRequest) -> Wire:
    return request.param


@pytest.fixture(params=_SILENT, ids=lambda wire: wire.name)
def silent_wire(request: pytest.FixtureRequest) -> Wire:
    return request.param


@pytest.fixture
def router() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as mock:
        yield mock


@pytest.fixture
def download() -> Iterator[AsyncMock]:
    with patch(_DOWNLOAD, AsyncMock(return_value=_video_response())) as mock:
        yield mock


@pytest.fixture
def instant_sleep() -> Iterator[None]:
    with patch("asyncio.sleep", AsyncMock()):
        yield


async def _abort_once(wire: Wire, reached: Callable[[], bool]) -> None:
    """Start a generation, abort it as soon as ``reached()`` holds, and wait until the abort has been handled."""
    task = asyncio.create_task(wire.provider().generate("a prompt", wire.config()))
    while not reached():
        await asyncio.sleep(0.005)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.usefixtures("download", "instant_sleep")
class TestReadFailuresNeverResubmit:
    async def test_a_status_read_that_fails_once_does_not_submit_again(
        self, wire: Wire, router: respx.MockRouter
    ) -> None:
        mounted = wire.mount(router)
        mounted.status.side_effect = [httpx.Response(502), mounted.running(), mounted.finished()]

        output = await wire.provider().generate("a prompt", wire.config())

        assert mounted.submit.call_count == 1
        assert mounted.status.call_count == 3
        assert output.assets[0].data == VIDEO_BYTES

    async def test_a_download_that_fails_once_does_not_submit_again(
        self, wire: Wire, router: respx.MockRouter, download: AsyncMock
    ) -> None:
        mounted = wire.mount(router)
        mounted.status.side_effect = [mounted.finished()]
        download.side_effect = [_video_response(503), _video_response()]

        output = await wire.provider().generate("a prompt", wire.config())

        assert mounted.submit.call_count == 1
        assert download.await_count == 2
        assert output.assets[0].data == VIDEO_BYTES

    async def test_a_job_the_vendor_reports_failed_raises_its_message(
        self, wire: Wire, router: respx.MockRouter
    ) -> None:
        mounted = wire.mount(router)
        mounted.status.side_effect = [mounted.running(), mounted.failed()]

        with pytest.raises(RuntimeError, match="upstream says no"):
            await wire.provider().generate("a prompt", wire.config())

        assert mounted.submit.call_count == 1


@pytest.mark.usefixtures("download", "instant_sleep")
class TestSubmissionIsSentAgainOnlyWhenNeverReceived:
    @pytest.mark.parametrize(
        "unreceived",
        [lambda: httpx.ConnectError("refused"), lambda: httpx.Response(429)],
        ids=["connection-refused", "rate-limited"],
    )
    async def test_a_request_the_service_never_received_is_sent_again(
        self, wire: Wire, router: respx.MockRouter, unreceived: Callable[[], httpx.Response | Exception]
    ) -> None:
        mounted = wire.mount(router)
        mounted.submit.side_effect = [unreceived(), mounted.submitted()]
        mounted.status.side_effect = [mounted.finished()]

        output = await wire.provider().generate("a prompt", wire.config())

        assert mounted.submit.call_count == 2
        assert output.assets[0].data == VIDEO_BYTES

    @pytest.mark.parametrize(
        "unknown",
        [lambda: httpx.Response(500), lambda: httpx.ReadTimeout("no answer")],
        ids=["server-error", "read-timeout"],
    )
    async def test_a_request_the_service_may_have_accepted_is_not_sent_again(
        self, wire: Wire, router: respx.MockRouter, unknown: Callable[[], httpx.Response | Exception]
    ) -> None:
        mounted = wire.mount(router)
        mounted.submit.side_effect = [unknown()]

        with pytest.raises((httpx.HTTPStatusError, httpx.ReadTimeout)):
            await wire.provider().generate("a prompt", wire.config())

        assert mounted.submit.call_count == 1

    async def test_a_request_the_service_refused_is_not_sent_again(self, wire: Wire, router: respx.MockRouter) -> None:
        mounted = wire.mount(router)
        mounted.submit.side_effect = [httpx.Response(400, json={"error": "invalid request"})]

        with pytest.raises(httpx.HTTPStatusError):
            await wire.provider().generate("a prompt", wire.config())

        assert mounted.submit.call_count == 1


@pytest.mark.usefixtures("download", "instant_sleep")
class TestVendorSpecificSubmission:
    async def test_xai_resends_with_the_idempotency_key_of_the_first_attempt(self, router: respx.MockRouter) -> None:
        wire = next(wire for wire in WIRES if wire.name == "xai")
        mounted = wire.mount(router)
        mounted.submit.side_effect = [httpx.ConnectError("refused"), mounted.submitted(), mounted.submitted()]
        mounted.status.side_effect = [mounted.finished(), mounted.finished()]

        await wire.provider().generate("a prompt", wire.config())
        await wire.provider().generate("another prompt", wire.config())

        keys = [call.request.headers["x-idempotency-key"] for call in mounted.submit.calls]
        assert len(keys) == 3
        assert keys[0] == keys[1]
        assert keys[2] != keys[0]

    async def test_minimax_does_not_resend_a_refusal_carried_in_a_200_answer(self, router: respx.MockRouter) -> None:
        wire = next(wire for wire in WIRES if wire.name == "minimax")
        mounted = wire.mount(router)
        refusal = {"base_resp": {"status_code": 1004, "status_msg": "authentication failed"}}
        mounted.submit.side_effect = [httpx.Response(200, json=refusal)]

        with pytest.raises(UpstreamRefusedError, match="1004"):
            await wire.provider().generate("a prompt", wire.config())

        assert mounted.submit.call_count == 1


@pytest.mark.usefixtures("download")
class TestAbort:
    async def test_an_abort_while_waiting_cancels_the_job_upstream_exactly_once(
        self, cancelling_wire: Wire, router: respx.MockRouter
    ) -> None:
        mounted = cancelling_wire.mount(router)
        mounted.status.mock(return_value=mounted.running())

        await _abort_once(cancelling_wire, lambda: mounted.status.call_count >= 2)

        assert mounted.submit.call_count == 1
        assert mounted.cancel is not None
        assert mounted.cancel.call_count == 1

    async def test_an_abort_sends_nothing_where_the_vendor_has_no_cancel_interface(
        self, silent_wire: Wire, router: respx.MockRouter
    ) -> None:
        mounted = silent_wire.mount(router)
        mounted.status.mock(return_value=mounted.running())

        await _abort_once(silent_wire, lambda: mounted.status.call_count >= 2)

        assert router.calls.call_count == mounted.submit.call_count + mounted.status.call_count

    async def test_an_abort_after_the_job_finished_does_not_cancel_it(
        self, cancelling_wire: Wire, router: respx.MockRouter, download: AsyncMock
    ) -> None:
        mounted = cancelling_wire.mount(router)
        mounted.status.mock(return_value=mounted.finished())

        async def _stalled_download(*_args: object, **_kwargs: object) -> httpx.Response:
            await asyncio.sleep(3600)
            return _video_response()

        download.side_effect = _stalled_download

        await _abort_once(cancelling_wire, lambda: download.await_count >= 1)

        assert mounted.cancel is not None
        assert mounted.cancel.call_count == 0
