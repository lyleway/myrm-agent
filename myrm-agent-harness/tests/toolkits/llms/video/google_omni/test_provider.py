"""What the Google Gemini Omni provider is and what it sends.

[POS]
Its identity and declared limits against Google's documented ones, the create request (address, key header, body in
Google's notation, clamping and omission of options) and the availability probe.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING

import httpx
import pytest

from myrm_agent_harness.toolkits.llms.video.providers.google_provider import GoogleOmniProvider
from tests.toolkits.llms.video.google_omni import docs
from tests.toolkits.llms.video.google_omni.support import cfg, ok, sent

if TYPE_CHECKING:
    from unittest.mock import AsyncMock

    import respx

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
_URI_FORMAT = {"type": "video", "delivery": "uri"}


class TestIdentity:
    def test_the_provider_is_gemini_with_the_omni_model(self) -> None:
        provider = GoogleOmniProvider()
        assert provider.provider_id == "gemini"
        assert provider.default_model == "gemini-omni-1.2-flash"
        assert [model.id for model in provider.supported_models] == ["gemini-omni-1.2-flash"]

    def test_the_declared_limits_are_the_ones_google_documents(self) -> None:
        capabilities = GoogleOmniProvider().capabilities
        assert capabilities.supported_durations == docs.OFFICIAL_DURATION_SECONDS
        assert capabilities.max_duration_seconds == max(docs.OFFICIAL_DURATION_SECONDS)
        assert capabilities.max_input_images == 6
        assert capabilities.max_input_videos == 0
        assert capabilities.supports_audio is False
        assert capabilities.supports_resolution is True
        modes = capabilities.mode_capabilities
        assert modes is not None
        for mode in (modes.generate, modes.image_to_video):
            assert mode is not None
            assert tuple(mode.supported_aspect_ratios) == docs.OFFICIAL_ASPECT_RATIOS
            assert tuple(mode.supported_durations) == docs.OFFICIAL_DURATION_SECONDS

    def test_the_run_deadline_never_drops_below_googles_recommendation(self) -> None:
        """One call answers only when the video is done: a short configured deadline would throw the video away."""
        provider = GoogleOmniProvider()
        assert provider.run_deadline_seconds(cfg(timeout_seconds=30)) == 900.0
        assert provider.run_deadline_seconds(cfg(timeout_seconds=300)) == 900.0

    def test_a_config_can_raise_the_run_deadline(self) -> None:
        assert GoogleOmniProvider().run_deadline_seconds(cfg(timeout_seconds=1500)) == 1500.0

    async def test_the_clients_read_timeout_follows_the_run_deadline(self) -> None:
        async with GoogleOmniProvider().open_client(cfg(timeout_seconds=300)) as client:
            assert client.timeout.read == 900.0

    def test_a_missing_key_is_refused_before_any_request(self) -> None:
        with pytest.raises(ValueError, match="Google API key missing"):
            GoogleOmniProvider().open_client(cfg(api_key=None))


@pytest.mark.usefixtures("download")
class TestRequest:
    async def test_a_prompt_asks_for_a_video_delivered_as_a_file_address(self, created: respx.Route) -> None:
        await GoogleOmniProvider().generate("a fox in the snow", cfg())

        assert str(created.calls.last.request.url) == f"{docs.API_ROOT}/interactions"
        assert sent(created) == {
            "model": "gemini-omni-1.2-flash",
            "input": [{"type": "text", "text": "a fox in the snow"}],
            "response_format": _URI_FORMAT,
        }
        assert _URI_FORMAT["delivery"] in docs.OFFICIAL_DELIVERIES

    @pytest.mark.parametrize(
        ("options", "expected"),
        [
            ({"duration_seconds": 12, "aspect_ratio": "9:16", "resolution": "1080p"}, ("12s", "9:16", "1080p")),
            ({"duration_seconds": 3, "aspect_ratio": "16:9", "resolution": "360p"}, ("3s", "16:9", "360p")),
            ({"duration_seconds": 15, "resolution": "4K"}, ("15s", None, "4k")),
            ({"resolution": " 720P "}, (None, None, "720p")),
        ],
    )
    async def test_video_options_are_sent_in_googles_notation(
        self, created: respx.Route, options: dict[str, object], expected: tuple[str | None, str | None, str | None]
    ) -> None:
        await GoogleOmniProvider().generate("a fox", cfg(), **options)  # type: ignore[arg-type]

        response_format = sent(created)["response_format"]
        assert isinstance(response_format, dict)
        for field, value in zip(("duration", "aspect_ratio", "resolution"), expected, strict=True):
            assert response_format.get(field) == value
        for field, official in (
            ("aspect_ratio", docs.OFFICIAL_ASPECT_RATIOS),
            ("resolution", docs.OFFICIAL_RESOLUTIONS),
        ):
            assert response_format.get(field, official[0]) in official

    @pytest.mark.parametrize(("asked", "sent_duration"), [(1, "3s"), (2, "3s"), (16, "15s"), (99, "15s")])
    async def test_a_duration_outside_the_documented_range_is_clamped(
        self, created: respx.Route, asked: int, sent_duration: str
    ) -> None:
        await GoogleOmniProvider().generate("a fox", cfg(), duration_seconds=asked)

        assert sent(created)["response_format"] == {**_URI_FORMAT, "duration": sent_duration}

    async def test_an_aspect_ratio_or_resolution_google_does_not_list_is_left_to_its_defaults(
        self, created: respx.Route
    ) -> None:
        await GoogleOmniProvider().generate("a fox", cfg(), aspect_ratio="4:3", resolution="8k")

        assert sent(created)["response_format"] == _URI_FORMAT

    async def test_the_config_defaults_apply_unless_the_request_names_an_option(self, created: respx.Route) -> None:
        config = cfg(default_duration_seconds=6, default_aspect_ratio="9:16", default_resolution="1080p")

        await GoogleOmniProvider().generate("a fox", config)
        assert sent(created)["response_format"] == {
            **_URI_FORMAT,
            "duration": "6s",
            "aspect_ratio": "9:16",
            "resolution": "1080p",
        }

        await GoogleOmniProvider().generate("a fox", config, duration_seconds=9, resolution="720p")
        assert sent(created)["response_format"] == {
            **_URI_FORMAT,
            "duration": "9s",
            "aspect_ratio": "9:16",
            "resolution": "720p",
        }

    async def test_reference_images_precede_the_prompt(self, created: respx.Route) -> None:
        await GoogleOmniProvider().generate("make them dance", cfg(), reference_images=[_PNG, _JPEG])

        assert sent(created)["input"] == [
            {"type": "image", "data": base64.b64encode(_PNG).decode(), "mime_type": "image/png"},
            {"type": "image", "data": base64.b64encode(_JPEG).decode(), "mime_type": "image/jpeg"},
            {"type": "text", "text": "make them dance"},
        ]
        assert {"image/png", "image/jpeg"} <= set(docs.OFFICIAL_IMAGE_MIME_TYPES)

    @pytest.mark.parametrize(
        ("request_model", "config_model", "expected"),
        [
            ("gemini-omni-x", "gemini-omni-y", "gemini-omni-x"),
            (None, "gemini-omni-y", "gemini-omni-y"),
            (None, "", "gemini-omni-1.2-flash"),
        ],
    )
    async def test_the_model_is_the_requests_then_the_configs_then_the_default(
        self, created: respx.Route, request_model: str | None, config_model: str, expected: str
    ) -> None:
        await GoogleOmniProvider().generate("a fox", cfg(model=config_model), model=request_model)

        assert sent(created)["model"] == expected

    async def test_options_google_does_not_offer_are_not_sent(self, created: respx.Route) -> None:
        await GoogleOmniProvider().generate(
            "a fox", cfg(), enable_audio=True, extra_params={"negative_prompt": "blurry", "seed": 7}
        )

        assert set(sent(created)) == {"model", "input", "response_format"}

    async def test_the_key_rides_in_a_header_and_never_in_an_address(
        self, router: respx.MockRouter, created: respx.Route, download: AsyncMock
    ) -> None:
        await GoogleOmniProvider().generate("a fox", cfg())

        assert router.calls.call_count == 2
        for call in router.calls:
            assert call.request.headers["x-goog-api-key"] == "test-key"
            assert "test-key" not in str(call.request.url)
        assert download.await_args is not None
        assert "test-key" not in download.await_args.args[0]

    async def test_a_configured_base_url_hosts_every_request(
        self, router: respx.MockRouter, download: AsyncMock
    ) -> None:
        root = "https://gateway.example.com/google/v1beta"
        router.post(f"{root}/interactions").mock(return_value=ok(docs.completed_interaction()))
        router.get(f"{root}/files/{docs.SAMPLE_FILE_ID}").mock(return_value=ok(docs.file_resource("ACTIVE")))

        await GoogleOmniProvider().generate("a fox", cfg(base_url="https://gateway.example.com/google/"))

        assert download.await_args is not None
        assert download.await_args.args[0] == f"{root}/files/{docs.SAMPLE_FILE_ID}:download?alt=media"


class TestHealthCheck:
    async def test_a_key_google_accepts_is_healthy(self, router: respx.MockRouter) -> None:
        route = router.get(f"{docs.API_ROOT}/models").mock(return_value=ok({"models": []}))

        assert await GoogleOmniProvider().health_check(cfg()) is True

        request = route.calls.last.request
        assert request.headers["x-goog-api-key"] == "test-key"
        assert dict(request.url.params) == {"pageSize": "1"}

    @pytest.mark.parametrize("status_code", [400, 401, 403, 500])
    async def test_a_key_google_refuses_is_not_healthy(self, router: respx.MockRouter, status_code: int) -> None:
        router.get(f"{docs.API_ROOT}/models").mock(return_value=httpx.Response(status_code))

        assert await GoogleOmniProvider().health_check(cfg()) is False

    async def test_an_unreachable_google_is_not_healthy(self, router: respx.MockRouter) -> None:
        router.get(f"{docs.API_ROOT}/models").mock(side_effect=httpx.ConnectError("refused"))

        assert await GoogleOmniProvider().health_check(cfg()) is False

    async def test_without_a_key_nothing_is_sent(self, router: respx.MockRouter) -> None:
        assert await GoogleOmniProvider().health_check(cfg(api_key=None)) is False
        assert router.calls.call_count == 0
